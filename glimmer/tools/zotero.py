#!/usr/bin/env python3
"""Zotero / CSL-JSON / BibTeX importer into Glimmer RO-KB `reference` nodes (`glimmer import-zotero`).

Supports:
  1. Zotero CSL-JSON exports (`.json`)
  2. Zotero REST API v3 item arrays (`.json` or live `--user` / `--group` fetch)
  3. BibTeX exports (`.bib`)
  4. Plain DOI / structured item dictionaries (reused by MCP and Workbench)

Deduplicates against existing `reference` and `publication` nodes by normalized DOI,
citekey, or title, links optional `--concept` targets with an epistemic stance edge,
and runs `glimmer sync`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Optional
import urllib.parse
import urllib.request

from glimmer.tools.sync import (
    _slugify,
    _utc_now_iso,
    _write_md_sidecar,
    compile_relational_edges,
    compute_body_hash,
    sync_rokb,
)
from glimmer.tools.validate import iter_sidecar_paths, read_sidecar


ALLOWED_STANCES = {
    "addresses-concept",
    "supports",
    "challenges",
    "contradicts",
    "overlaps-with",
    "extends",
}


def normalize_doi(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.I).strip()
    s = s.rstrip(".,;)")
    return s.lower() if s.startswith("10.") else ""


def _norm_title_key(title: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()


def _extract_year(raw: Any) -> Optional[int]:
    if isinstance(raw, int) and 1000 <= raw <= 2999:
        return raw
    m = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(raw or ""))
    return int(m.group(1)) if m else None


def _clean_tex(text: str) -> str:
    s = re.sub(r"[{}]", "", text or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parse_bibtex_entries(bib_text: str) -> list[dict[str, Any]]:
    """Lightweight stdlib BibTeX parser handling nested braces and quoted values."""
    items: list[dict[str, Any]] = []
    idx = 0
    n = len(bib_text or "")
    while idx < n:
        at = bib_text.find("@", idx)
        if at < 0:
            break
        m_head = re.match(r"@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,", bib_text[at:])
        if not m_head:
            idx = at + 1
            continue
        entry_type = m_head.group(1).lower()
        citekey = m_head.group(2).strip()
        pos = at + m_head.end()
        depth = 1
        start_body = pos
        in_quote = False
        while pos < n and depth > 0:
            ch = bib_text[pos]
            if ch == '"' and (pos == 0 or bib_text[pos - 1] != "\\"):
                in_quote = not in_quote
            elif not in_quote:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            pos += 1
        body_raw = bib_text[start_body : max(start_body, pos - 1)]
        idx = pos
        if entry_type in ("comment", "preamble", "string"):
            continue

        fields: dict[str, str] = {}
        fpos = 0
        bn = len(body_raw)
        while fpos < bn:
            m_key = re.search(r"([A-Za-z0-9_-]+)\s*=\s*", body_raw[fpos:])
            if not m_key:
                break
            fkey = m_key.group(1).lower()
            vstart = fpos + m_key.end()
            if vstart >= bn:
                break
            lead = body_raw[vstart]
            if lead == "{":
                bdepth = 1
                cur = vstart + 1
                while cur < bn and bdepth > 0:
                    if body_raw[cur] == "{":
                        bdepth += 1
                    elif body_raw[cur] == "}":
                        bdepth -= 1
                    cur += 1
                val = body_raw[vstart + 1 : max(vstart + 1, cur - 1)]
                fpos = cur
            elif lead == '"':
                cur = vstart + 1
                while cur < bn:
                    if body_raw[cur] == '"' and body_raw[cur - 1] != "\\":
                        break
                    cur += 1
                val = body_raw[vstart + 1 : cur]
                fpos = cur + 1
            else:
                m_bare = re.match(r"([^,\n]+)", body_raw[vstart:])
                val = m_bare.group(1).strip() if m_bare else ""
                fpos = vstart + (m_bare.end() if m_bare else 1)
            fields[fkey] = _clean_tex(val)
            while fpos < bn and body_raw[fpos] in " ,\t\r\n":
                fpos += 1

        title = fields.get("title") or ""
        if not title:
            continue
        raw_authors = [a.strip() for a in re.split(r"\s+and\s+", fields.get("author") or "") if a.strip()]
        authors = []
        for a in raw_authors:
            if "," in a:
                last, first = [x.strip() for x in a.split(",", 1)]
                authors.append(f"{first} {last}".strip())
            else:
                authors.append(a)
        ref_kind = "preprint" if entry_type in ("unpublished", "preprint") else (
            "book" if entry_type == "book" else ("chapter" if entry_type in ("incollection", "inbook") else "paper")
        )
        items.append({
            "citekey": citekey,
            "ref_kind": ref_kind,
            "title": title,
            "authors": authors,
            "year": _extract_year(fields.get("year") or fields.get("date")),
            "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "",
            "doi": normalize_doi(fields.get("doi") or fields.get("url")),
            "url": fields.get("url") or "",
            "abstract": fields.get("abstract") or "",
            "notes": fields.get("note") or fields.get("annote") or "",
        })
    return items


def normalize_zotero_record(raw: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Normalize a Zotero API v3 item, CSL-JSON record, or MCP item dict."""
    if not isinstance(raw, dict):
        return None
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    item_type = str(data.get("itemType") or data.get("type") or "paper").lower()
    if item_type in ("attachment", "note", "annotation"):
        return None

    title = str(data.get("title") or data.get("name") or "").strip()
    if not title:
        return None

    # Authors: Zotero API `creators`, CSL-JSON `author`, or plain `authors` list
    authors: list[str] = []
    if isinstance(data.get("authors"), list):
        authors = [str(a).strip() for a in data["authors"] if str(a).strip()]
    elif isinstance(data.get("creators"), list):
        for cr in data["creators"]:
            if not isinstance(cr, dict):
                continue
            full = str(cr.get("name") or f"{cr.get('firstName', '')} {cr.get('lastName', '')}").strip()
            if full:
                authors.append(full)
    elif isinstance(data.get("author"), list):
        for au in data["author"]:
            if isinstance(au, dict):
                full = str(au.get("literal") or f"{au.get('given', '')} {au.get('family', '')}").strip()
                if full:
                    authors.append(full)
            elif str(au).strip():
                authors.append(str(au).strip())

    # Year: Zotero `date`, CSL-JSON `issued.date-parts`, or `year`
    year = _extract_year(data.get("year") or data.get("date"))
    if year is None and isinstance(data.get("issued"), dict):
        dp = data["issued"].get("date-parts")
        if isinstance(dp, list) and dp and isinstance(dp[0], list) and dp[0]:
            year = _extract_year(dp[0][0])

    doi = normalize_doi(data.get("DOI") or data.get("doi") or data.get("url"))
    if not doi and isinstance(data.get("extra"), str):
        m_doi = re.search(r"DOI:\s*(\S+)", data["extra"], flags=re.I)
        if m_doi:
            doi = normalize_doi(m_doi.group(1))

    venue = str(
        data.get("publicationTitle")
        or data.get("container-title")
        or data.get("proceedingsTitle")
        or data.get("bookTitle")
        or data.get("venue")
        or data.get("publisher")
        or ""
    ).strip()

    zkey = str(raw.get("key") or data.get("key") or data.get("zotero_key") or data.get("citekey") or data.get("id") or "").strip()
    if "/" in zkey:
        zkey = zkey.rsplit("/", 1)[-1]

    tags: list[str] = []
    for t in (data.get("tags") or []):
        if isinstance(t, dict) and t.get("tag"):
            tags.append(str(t["tag"]).strip())
        elif isinstance(t, str) and t.strip():
            tags.append(t.strip())

    kind_map = {
        "preprint": "preprint",
        "book": "book",
        "booksection": "chapter",
        "chapter": "chapter",
        "report": "report",
    }
    ref_kind = kind_map.get(item_type.replace("-", ""), "paper")
    abstract = str(data.get("abstractNote") or data.get("abstract") or "").strip()
    notes = str(data.get("notes") or data.get("note") or "").strip()
    url = str(data.get("url") or data.get("URL") or (f"https://doi.org/{doi}" if doi else "")).strip()

    first_last = _slugify(authors[0].split()[-1]) if authors else "anon"
    yr_str = str(year) if year else "nd"
    short_t = _slugify(" ".join(title.split()[:4]))[:28].strip("-")
    citekey = _slugify(zkey)[:32].strip("-") if (zkey and not zkey.isdigit() and len(zkey) >= 4) else f"{first_last}-{yr_str}-{short_t}".strip("-")

    return {
        "citekey": citekey,
        "zotero_key": zkey,
        "ref_kind": ref_kind,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "url": url,
        "abstract": abstract,
        "notes": notes,
        "tags": tags,
        "stance": str(data.get("stance") or "addresses-concept").strip(),
        "concept_ids": [str(c).strip() for c in (data.get("concept_ids") or data.get("addresses_concepts") or []) if str(c).strip()],
    }


def parse_any_zotero_payload(raw_text_or_obj: Any) -> list[dict[str, Any]]:
    """Parse CSL-JSON, Zotero API JSON, BibTeX text, or a list of item dicts."""
    if isinstance(raw_text_or_obj, list):
        return [r for r in (normalize_zotero_record(x) for x in raw_text_or_obj) if r]
    if isinstance(raw_text_or_obj, dict):
        if isinstance(raw_text_or_obj.get("items"), list):
            return [r for r in (normalize_zotero_record(x) for x in raw_text_or_obj["items"]) if r]
        one = normalize_zotero_record(raw_text_or_obj)
        return [one] if one else []

    txt = str(raw_text_or_obj or "").strip()
    if not txt:
        return []
    if txt.startswith(("[", "{")):
        parsed = json.loads(txt)
        return parse_any_zotero_payload(parsed)
    if "@" in txt and "{" in txt:
        return [r for r in (normalize_zotero_record(x) for x in parse_bibtex_entries(txt)) if r]
    return []


def fetch_zotero_api_items(
    *,
    user_id: Optional[str] = None,
    group_id: Optional[str] = None,
    collection_key: Optional[str] = None,
    api_key: Optional[str] = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if bool(user_id) == bool(group_id):
        raise ValueError("Specify exactly one of --user <zotero_user_id> or --group <zotero_group_id>")
    prefix = f"users/{urllib.parse.quote(str(user_id))}" if user_id else f"groups/{urllib.parse.quote(str(group_id))}"
    coll = f"/collections/{urllib.parse.quote(str(collection_key))}" if collection_key else ""
    lim = max(1, min(int(limit), 100))
    url = f"https://api.zotero.org/{prefix}{coll}/items/top?format=json&limit={lim}"
    headers = {"Zotero-API-Version": "3", "Accept": "application/json"}
    token = api_key or os.environ.get("ZOTERO_API_KEY", "").strip()
    if token:
        headers["Zotero-API-Key"] = token
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return parse_any_zotero_payload(data)


def import_zotero_to_rokb(
    rokb: Path,
    records: list[dict[str, Any]],
    *,
    concept_ids: Optional[list[str]] = None,
    stance: str = "addresses-concept",
    dry_run: bool = False,
) -> dict[str, Any]:
    if stance not in ALLOWED_STANCES:
        raise ValueError(f"Unsupported stance `{stance}`; expected one of {sorted(ALLOWED_STANCES)}")
    rokb = Path(rokb)
    existing_dois: dict[str, str] = {}
    existing_titles: dict[str, str] = {}
    existing_ids: set[str] = set()
    program_id: Optional[str] = None

    for p in iter_sidecar_paths(rokb):
        try:
            fm, _ = read_sidecar(p)
        except ValueError:
            continue
        nid = str(fm.get("id") or "")
        if not nid:
            continue
        existing_ids.add(nid)
        if fm.get("type") == "program" and program_id is None:
            program_id = nid
        if fm.get("type") in ("reference", "publication"):
            d = normalize_doi(fm.get("doi") or fm.get("url"))
            if d:
                existing_dois[d] = nid
            tk = _norm_title_key(fm.get("title") or fm.get("name"))
            if tk:
                existing_titles[tk] = nid

    for cid in (concept_ids or []):
        if cid not in existing_ids:
            raise KeyError(f"Target concept `{cid}` not found in {rokb}")

    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    now_iso = _utc_now_iso()
    ref_dir = rokb / "references"
    if not dry_run:
        ref_dir.mkdir(parents=True, exist_ok=True)

    for rec in records:
        doi = normalize_doi(rec.get("doi"))
        tkey = _norm_title_key(rec.get("title"))
        dup_id = (existing_dois.get(doi) if doi else None) or (existing_titles.get(tkey) if tkey else None)
        if dup_id:
            skipped.append({"title": rec["title"], "doi": doi, "existing-id": dup_id})
            continue

        base_slug = _slugify(rec.get("citekey") or rec["title"])[:46].strip("-")
        nid = base_slug if base_slug.startswith("ref-") else f"ref-{base_slug}"
        suffix = 2
        while nid in existing_ids:
            nid = f"ref-{base_slug[:42].strip('-')}-{suffix}"
            suffix += 1
        existing_ids.add(nid)
        if doi:
            existing_dois[doi] = nid
        if tkey:
            existing_titles[tkey] = nid

        rec_stance = rec.get("stance") if rec.get("stance") in ALLOWED_STANCES else stance
        linked_concepts = [c for c in (list(concept_ids or []) + list(rec.get("concept_ids") or [])) if c in existing_ids]
        linked_concepts = list(dict.fromkeys(linked_concepts))

        edges: list[dict[str, str]] = []
        if program_id:
            edges.append({"type": "in-program", "target": program_id})
        for cid in linked_concepts:
            edges.append({"type": "addresses-concept", "target": cid})
            if rec_stance != "addresses-concept":
                edges.append({"type": rec_stance, "target": cid})

        fm: dict[str, Any] = {
            "id": nid,
            "type": "reference",
            "ref-kind": rec.get("ref_kind") or "paper",
            "pub-status": "preprint" if rec.get("ref_kind") == "preprint" else "published",
            "name": f"{rec['title']} ({rec['year']})" if rec.get("year") else rec["title"],
            "title": rec["title"],
            "created": now_iso,
            "modified": now_iso,
        }
        if rec.get("authors"):
            fm["authors"] = rec["authors"]
        if rec.get("year"):
            fm["year"] = int(rec["year"])
        if rec.get("venue"):
            fm["venue"] = rec["venue"]
        if doi:
            fm["doi"] = doi
        if rec.get("url"):
            fm["url"] = rec["url"]
        if rec.get("citekey"):
            fm["citekey"] = rec["citekey"]
        fm["edges"] = compile_relational_edges({**fm, "edges": edges})

        body_parts = [f"\n# {rec['title']}\n"]
        if rec.get("abstract"):
            body_parts.append(f"\n## Abstract\n\n{rec['abstract']}\n")
        if rec.get("notes"):
            body_parts.append(f"\n## Zotero Reading Notes (Contributor Annotation)\n\n{rec['notes']}\n")
        body = "".join(body_parts)
        fm["provenance-hash"] = compute_body_hash(body)

        rel_path = f"references/{nid}.md"
        if not dry_run:
            _write_md_sidecar(rokb / rel_path, fm, body)
        imported.append({"id": nid, "title": rec["title"], "doi": doi, "path": rel_path, "concepts": linked_concepts})

    sync_res = sync_rokb(rokb, check=False) if (imported and not dry_run) else {"errors": [], "warnings": []}
    return {
        "rokb": str(rokb),
        "dry-run": dry_run,
        "imported-count": len(imported),
        "skipped-duplicates-count": len(skipped),
        "imported": imported,
        "skipped-duplicates": skipped,
        "errors": sync_res["errors"],
        "warnings": sync_res["warnings"],
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer import-zotero",
        description="Import Zotero CSL-JSON, BibTeX (.bib), or live Zotero API collections as Glimmer `reference` nodes.",
    )
    ap.add_argument("rokb", help="path to Glimmer RO-KB directory")
    ap.add_argument("source", nargs="?", default=None, help="path to Zotero .json (CSL-JSON / API) or .bib export file")
    ap.add_argument("--user", dest="user_id", default=None, help="Zotero user ID for live API fetch")
    ap.add_argument("--group", dest="group_id", default=None, help="Zotero group ID for live API fetch")
    ap.add_argument("--collection", default=None, help="optional Zotero collection key")
    ap.add_argument("--limit", type=int, default=50, help="max items for live Zotero API fetch")
    ap.add_argument("--concept", action="append", dest="concepts", help="link imported items to this concept node ID (repeatable)")
    ap.add_argument("--stance", choices=sorted(ALLOWED_STANCES), default="addresses-concept", help="epistemic stance edge toward --concept")
    ap.add_argument("--dry-run", action="store_true", help="preview deduplication and node IDs without writing files")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    try:
        if args.source:
            src_path = Path(args.source)
            if not src_path.is_file():
                raise FileNotFoundError(f"Source file not found: {src_path}")
            records = parse_any_zotero_payload(src_path.read_text(encoding="utf-8"))
        elif args.user_id or args.group_id:
            records = fetch_zotero_api_items(
                user_id=args.user_id,
                group_id=args.group_id,
                collection_key=args.collection,
                limit=args.limit,
            )
        else:
            raise ValueError("Provide a Zotero .json / .bib export file or --user / --group for live Zotero API import")

        res = import_zotero_to_rokb(
            Path(args.rokb),
            records,
            concept_ids=args.concepts,
            stance=args.stance,
            dry_run=args.dry_run,
        )
    except (ValueError, KeyError, FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        verb = "Would import" if args.dry_run else "Imported"
        print(f"{verb} {res['imported-count']} Zotero reference(s) ({res['skipped-duplicates-count']} duplicate(s) skipped)")
        for item in res["imported"][:20]:
            print(f"  + {item['id']}: {item['title']}")
        for dup in res["skipped-duplicates"][:10]:
            print(f"  = {dup['existing-id']} (already present): {dup['title']}")
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
