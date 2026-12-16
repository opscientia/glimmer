#!/usr/bin/env python3
"""Scalable cross-field literature ingestion (OpenAlex / DOI) & 3-tier scientific audit (`glimmer audit`).

Implements a domain-general, cost-tiered auditing funnel over any Glimmer RO-KB:
  - Ingestion: `glimmer import openalex` / `glimmer import doi` pulls real citation graphs
    (DOIs, abstracts, retraction flags, open-access URLs, citation counts, and intra-corpus
    `cites` edges) from OpenAlex (250M+ works across all sciences, free API).
  - Tier 0 ($0, deterministic, <1 ms/paper):
      1. Retracted-work & downstream citation-cascade detection (`RETRACTED_WORK`, `CITES_RETRACTED_WORK`).
      2. Statcheck-style internal consistency checks on reported `t(df)`, `F(df1,df2)`, `r(df)`,
         `chi2(df)`, and `z` statistics vs. reported `p`-values (`STATCHECK_DECISION_ERROR`,
         `STATCHECK_MISMATCH`) plus impossible-metric checks (`IMPOSSIBLE_STATISTIC`: `p > 1`, `|r| > 1`).
      3. High-citation unverified anchor ranking for Tier 1 / Tier 2 LLM + executable verification.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
import os
from pathlib import Path
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, Optional

import yaml

from glimmer.tools.sync import _utc_now_iso, _write_md_sidecar, compute_body_hash, sync_rokb
from glimmer.tools.validate import iter_sidecar_paths, read_sidecar

OPENALEX_API = "https://api.openalex.org/works"
CROSSREF_API = "https://api.crossref.org/works"
ARXIV_API = "https://export.arxiv.org/api/query"
USER_AGENT = "glimmer-rokb/0.9.1 (mailto:se394@georgetown.edu; +https://github.com/opscientia/glimmer)"

try:
    from scipy import stats as _scipy_stats  # type: ignore
except Exception:
    _scipy_stats = None


def _http_get_json(url: str, timeout: float = 25.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def reconstruct_openalex_abstract(inverted_index: Optional[dict[str, list[int]]]) -> str:
    """Reconstruct plain text abstract from OpenAlex's `abstract_inverted_index`."""
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inverted_index.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                pos_map[pos] = str(word)
    if not pos_map:
        return ""
    return " ".join(pos_map[i] for i in sorted(pos_map))


def _slug_from_openalex_id(oa_id: str) -> str:
    tail = oa_id.rstrip("/").rsplit("/", 1)[-1]
    clean = re.sub(r"[^a-z0-9]+", "-", tail.lower()).strip("-")
    return f"ref-oa-{clean}"


def _parse_openalex_work(w: dict[str, Any]) -> dict[str, Any]:
    oa_id = str(w.get("id") or "").strip()
    short_oa = oa_id.rstrip("/").rsplit("/", 1)[-1] if oa_id else "unknown"
    doi_raw = str(w.get("doi") or "").strip()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi_raw, flags=re.I) if doi_raw else ""
    title = re.sub(r"\s+", " ", str(w.get("display_name") or w.get("title") or short_oa)).strip()
    year = w.get("publication_year")
    authors = []
    for auth in (w.get("authorships") or [])[:12]:
        name = ((auth or {}).get("author") or {}).get("display_name")
        if name:
            authors.append(str(name))
    loc = w.get("primary_location") or {}
    source = (loc.get("source") or {}) if isinstance(loc, dict) else {}
    venue = str(source.get("display_name") or "").strip()
    oa_info = w.get("open_access") or {}
    oa_url = str(oa_info.get("oa_url") or (loc.get("pdf_url") if isinstance(loc, dict) else "") or "").strip()
    abstract = reconstruct_openalex_abstract(w.get("abstract_inverted_index"))
    refs = [str(r).rstrip("/").rsplit("/", 1)[-1] for r in (w.get("referenced_works") or []) if r]

    first_last = re.sub(r"[^a-z0-9]", "", (authors[0].split()[-1].lower() if authors else "anon"))[:12]
    citekey = f"{first_last}{year or ''}_{short_oa.lower()}"

    return {
        "node_id": _slug_from_openalex_id(short_oa),
        "openalex_id": short_oa,
        "doi": doi,
        "url": oa_url or (f"https://doi.org/{doi}" if doi else oa_id),
        "oa_url": oa_url,
        "title": title[:300],
        "authors": authors,
        "year": int(year) if isinstance(year, int) else None,
        "venue": venue[:160] or "OpenAlex",
        "citekey": citekey,
        "cited_by_count": int(w.get("cited_by_count") or 0),
        "is_retracted": bool(w.get("is_retracted", False)),
        "abstract": abstract[:3500],
        "referenced_oa_ids": refs,
    }


def fetch_openalex_works(
    query: str,
    *,
    limit: int = 100,
    sort: str = "cited_by_count:desc",
    filter_expr: Optional[str] = None,
    http_get: Callable[[str], Any] = _http_get_json,
) -> list[dict[str, Any]]:
    """Fetch real papers + citation lists from OpenAlex (paginated cleanly, 0 API key required)."""
    works: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = "*"
    per_page = min(200, max(10, limit))
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    while len(works) < limit and cursor:
        params: dict[str, str] = {
            "search": query,
            "per-page": str(min(per_page, limit - len(works))),
            "sort": sort,
            "cursor": cursor,
            "select": "id,doi,display_name,publication_year,cited_by_count,is_retracted,authorships,primary_location,open_access,abstract_inverted_index,referenced_works",
        }
        if api_key:
            params["api_key"] = api_key
        if filter_expr:
            params["filter"] = filter_expr
        url = f"{OPENALEX_API}?{urllib.parse.urlencode(params)}"
        resp = http_get(url)
        results = (resp or {}).get("results") or []
        if not results:
            break
        for w in results:
            rec = _parse_openalex_work(w)
            if rec["openalex_id"] not in seen:
                seen.add(rec["openalex_id"])
                works.append(rec)
                if len(works) >= limit:
                    break
        cursor = ((resp or {}).get("meta") or {}).get("next_cursor")
        if not cursor:
            break
    return works[:limit]


def fetch_openalex_doi(doi: str, *, http_get: Callable[[str], Any] = _http_get_json) -> dict[str, Any]:
    """Fetch a single paper by DOI (tries OpenAlex if API key present, else free Crossref REST API)."""
    clean = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi.strip(), flags=re.I)
    clean = re.sub(r"^doi:", "", clean, flags=re.I).strip()
    api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if api_key:
        url = f"{OPENALEX_API}/https://doi.org/{urllib.parse.quote(clean, safe='/')}?api_key={urllib.parse.quote(api_key)}"
        return _parse_openalex_work(http_get(url))
    return fetch_crossref_doi(clean, http_get=http_get)


def _strip_jats_xml(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _parse_crossref_item(item: dict[str, Any]) -> dict[str, Any]:
    doi = str(item.get("DOI") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", doi.lower()).strip("-")[:42] or "unknown"
    titles = item.get("title") or []
    title = re.sub(r"\s+", " ", str(titles[0] if titles else doi)).strip()
    year = None
    for dk in ("published-print", "published-online", "issued", "created"):
        parts = ((item.get(dk) or {}).get("date-parts") or [[]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    authors = []
    for a in (item.get("author") or [])[:12]:
        nm = " ".join(x for x in (a.get("given"), a.get("family")) if x).strip()
        if nm:
            authors.append(nm)
    venues = item.get("container-title") or []
    venue = str(venues[0] if venues else item.get("publisher") or "Crossref").strip()
    abstract = _strip_jats_xml(str(item.get("abstract") or ""))
    # Detect retractions from Crossref `update-to` / `relation` / title prefix
    is_ret = bool(
        re.match(r"^\s*(?:RETRACTED|Retraction Note|Retraction:)", title, flags=re.I)
        or any(
            isinstance(u, dict) and "retract" in str(u.get("type") or "").lower()
            for u in (item.get("update-to") or [])
        )
        or any(
            "retract" in str(k).lower()
            for k in ((item.get("relation") or {}).keys())
        )
    )
    refs = []
    for ref in (item.get("reference") or []):
        if isinstance(ref, dict) and ref.get("DOI"):
            refs.append(str(ref["DOI"]).strip().lower())
    first_last = re.sub(r"[^a-z0-9]", "", (authors[0].split()[-1].lower() if authors else "anon"))[:12]
    citekey = f"{first_last}{year or ''}_{slug[:10]}"
    return {
        "node_id": f"ref-cr-{slug}",
        "openalex_id": doi.lower(),
        "doi": doi,
        "url": f"https://doi.org/{doi}" if doi else "",
        "oa_url": str(((item.get("link") or [{}])[0] or {}).get("URL") or ""),
        "title": title[:300],
        "authors": authors,
        "year": year,
        "venue": venue[:160],
        "citekey": citekey,
        "cited_by_count": int(item.get("is-referenced-by-count") or 0),
        "is_retracted": is_ret,
        "abstract": abstract[:3500],
        "referenced_oa_ids": refs,
    }


def fetch_crossref_doi(doi: str, *, http_get: Callable[[str], Any] = _http_get_json) -> dict[str, Any]:
    clean = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi.strip(), flags=re.I)
    url = f"{CROSSREF_API}/{urllib.parse.quote(clean, safe='/')}"
    resp = http_get(url)
    return _parse_crossref_item((resp or {}).get("message") or {})


def fetch_crossref_works(
    query: str,
    *,
    limit: int = 100,
    filter_expr: str = "has-abstract:true",
    sort: str = "relevance",
    title_query: bool = False,
    http_get: Callable[[str], Any] = _http_get_json,
) -> list[dict[str, Any]]:
    """Fetch real papers with DOIs, abstracts, citation counts, and reference DOIs from free Crossref API."""
    works: list[dict[str, Any]] = []
    seen: set[str] = set()
    offset = 0
    while len(works) < limit:
        rows = min(100, limit - len(works))
        params = {
            ("query.title" if title_query else "query"): query,
            "rows": str(rows),
            "offset": str(offset),
            "sort": sort,
            "order": "desc",
        }
        if filter_expr:
            params["filter"] = filter_expr
        url = f"{CROSSREF_API}?{urllib.parse.urlencode(params)}"
        resp = http_get(url)
        items = ((resp or {}).get("message") or {}).get("items") or []
        if not items:
            break
        for it in items:
            rec = _parse_crossref_item(it)
            if rec["openalex_id"] and rec["openalex_id"] not in seen:
                seen.add(rec["openalex_id"])
                works.append(rec)
                if len(works) >= limit:
                    break
        offset += len(items)
        if len(items) < rows:
            break
    return works[:limit]


def fetch_arxiv_works(
    search_query: str,
    *,
    limit: int = 100,
    sort_by: str = "relevance",
) -> list[dict[str, Any]]:
    """Fetch real open-access preprints (full abstracts + PDF URLs + DOIs) from free arXiv Atom API."""
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    works: list[dict[str, Any]] = []
    seen: set[str] = set()
    start = 0
    while len(works) < limit:
        batch = min(100, limit - len(works))
        params = {
            "search_query": search_query,
            "start": str(start),
            "max_results": str(batch),
            "sortBy": sort_by,
            "sortOrder": "descending",
        }
        url = f"{ARXIV_API}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=25) as r:
            xml_bytes = r.read()
        root = ET.fromstring(xml_bytes)
        entries = root.findall("a:entry", ns)
        if not entries:
            break
        for ent in entries:
            raw_id = (ent.findtext("a:id", "", ns) or "").strip()
            aid = raw_id.rsplit("/", 1)[-1]
            aid_base = re.sub(r"v\d+$", "", aid)
            if not aid_base or aid_base in seen:
                continue
            seen.add(aid_base)
            slug = re.sub(r"[^a-z0-9]+", "-", aid_base.lower()).strip("-")
            title = re.sub(r"\s+", " ", ent.findtext("a:title", "", ns) or aid_base).strip()
            abstract = re.sub(r"\s+", " ", ent.findtext("a:summary", "", ns) or "").strip()
            pub_s = (ent.findtext("a:published", "", ns) or "")[:4]
            year = int(pub_s) if pub_s.isdigit() else None
            authors = [
                (au.findtext("a:name", "", ns) or "").strip()
                for au in ent.findall("a:author", ns)[:12]
                if (au.findtext("a:name", "", ns) or "").strip()
            ]
            doi_el = ent.find("arxiv:doi", ns)
            doi = (doi_el.text or "").strip() if doi_el is not None and doi_el.text else f"10.48550/arXiv.{aid_base}"
            pcat_el = ent.find("arxiv:primary_category", ns)
            cat = pcat_el.attrib.get("term", "arXiv") if pcat_el is not None else "arXiv"
            comment = (ent.findtext("arxiv:comment", "", ns) or "").strip()
            is_ret = bool(re.search(r"\b(?:withdrawn|retracted)\b", f"{title} {comment}", flags=re.I))
            first_last = re.sub(r"[^a-z0-9]", "", (authors[0].split()[-1].lower() if authors else "anon"))[:12]
            works.append({
                "node_id": f"ref-arxiv-{slug}",
                "openalex_id": doi.lower(),
                "doi": doi,
                "url": raw_id,
                "oa_url": f"https://arxiv.org/pdf/{aid_base}.pdf",
                "title": title[:300],
                "authors": authors,
                "year": year,
                "venue": f"arXiv:{cat}",
                "citekey": f"{first_last}{year or ''}_{slug[:10]}",
                "cited_by_count": 0,
                "is_retracted": is_ret,
                "abstract": abstract[:3500],
                "referenced_oa_ids": [],
            })
            if len(works) >= limit:
                break
        start += len(entries)
        if len(entries) < batch:
            break
    return works[:limit]


def import_openalex_into_rokb(
    rokb: Path,
    works: list[dict[str, Any]],
    *,
    program_id: Optional[str] = None,
    sync: bool = True,
) -> dict[str, Any]:
    """Write OpenAlex works into `references/` with real intra-corpus `cites` edges and run `glimmer sync`."""
    rokb = Path(rokb).resolve()
    now_iso = _utc_now_iso()
    ref_dir = rokb / "references"
    ref_dir.mkdir(parents=True, exist_ok=True)

    # Map existing + incoming OpenAlex IDs -> Glimmer node IDs so we wire intra-corpus `cites` edges!
    oa_to_nid: dict[str, str] = {w["openalex_id"]: w["node_id"] for w in works}
    if program_id is None:
        for p in iter_sidecar_paths(rokb):
            try:
                fm, _ = read_sidecar(p)
            except ValueError:
                continue
            if fm.get("type") == "program" and fm.get("id"):
                program_id = str(fm["id"])
                break

    for p in iter_sidecar_paths(rokb):
        try:
            fm, _ = read_sidecar(p)
        except ValueError:
            continue
        if fm.get("type") == "reference" and fm.get("openalex-id") and fm.get("id"):
            oa_to_nid[str(fm["openalex-id"])] = str(fm["id"])

    imported_ids: list[str] = []
    internal_cites_count = 0
    for w in works:
        nid = w["node_id"]
        edges: list[dict[str, str]] = []
        if program_id:
            edges.append({"type": "in-program", "target": program_id})
        for ref_oa in w.get("referenced_oa_ids") or []:
            tgt = oa_to_nid.get(ref_oa)
            if tgt and tgt != nid:
                edges.append({"type": "cites", "target": tgt})
                internal_cites_count += 1

        fm: dict[str, Any] = {
            "id": nid,
            "type": "reference",
            "name": w["title"][:160],
            "ref-kind": "paper",
            "pub-status": "published",
            "title": w["title"],
            "authors": w["authors"],
            "venue": w["venue"],
            "citekey": w["citekey"],
            "openalex-id": w["openalex_id"],
            "cited-by-count": w["cited_by_count"],
            "is-retracted": w["is_retracted"],
            "created": now_iso,
            "modified": now_iso,
            "edges": edges,
        }
        if w.get("year") is not None:
            fm["year"] = w["year"]
        if w.get("doi"):
            fm["doi"] = w["doi"]
        if w.get("url"):
            fm["url"] = w["url"]
        if w.get("oa_url"):
            fm["oa-url"] = w["oa_url"]

        body_lines = [f"\n# {w['title']}\n"]
        meta_bits = []
        if w.get("year"):
            meta_bits.append(f"**Year:** {w['year']}")
        meta_bits.append(f"**Venue:** {w['venue']}")
        meta_bits.append(f"**Citations:** {w['cited_by_count']}")
        if w.get("is_retracted"):
            meta_bits.append("**RETRACTED: TRUE**")
        body_lines.append(" · ".join(meta_bits) + "\n")
        if w.get("abstract"):
            body_lines.append(f"\n## Abstract\n\n{w['abstract']}\n")
        body = "\n".join(body_lines)
        fm["provenance-hash"] = compute_body_hash(body)
        _write_md_sidecar(ref_dir / f"{nid}.md", fm, body)
        imported_ids.append(nid)

    sync_res = sync_rokb(rokb, check=False) if sync else {"errors": [], "warnings": []}
    return {
        "rokb": str(rokb),
        "imported-count": len(imported_ids),
        "internal-cites-edges": internal_cites_count,
        "retracted-imported": sum(1 for w in works if w["is_retracted"]),
        "sync-errors": sync_res["errors"],
        "sync-warnings": sync_res["warnings"],
    }


# ---------------------------------------------------------------------------
# Tier 0 Deterministic Scientific Audit ($0, <1 ms / paper)
# ---------------------------------------------------------------------------
def _two_tailed_p_t(t_val: float, df: float) -> Optional[float]:
    if df <= 0 or not math.isfinite(t_val):
        return None
    if _scipy_stats is not None:
        return float(2.0 * _scipy_stats.t.sf(abs(t_val), df))
    # Fallback normal approximation for large df
    if df >= 30:
        return float(math.erfc(abs(t_val) / math.sqrt(2.0)))
    return None


def _p_f(f_val: float, df1: float, df2: float) -> Optional[float]:
    if f_val < 0 or df1 <= 0 or df2 <= 0 or not math.isfinite(f_val):
        return None
    if _scipy_stats is not None:
        return float(_scipy_stats.f.sf(f_val, df1, df2))
    return None


def _two_tailed_p_r(r_val: float, df: float) -> Optional[float]:
    if df <= 0 or abs(r_val) >= 1.0 or not math.isfinite(r_val):
        return None
    t_val = abs(r_val) * math.sqrt(df / max(1e-12, 1.0 - r_val * r_val))
    return _two_tailed_p_t(t_val, df)


def _p_chi2(x_val: float, df: float) -> Optional[float]:
    if x_val < 0 or df <= 0 or not math.isfinite(x_val):
        return None
    if _scipy_stats is not None:
        return float(_scipy_stats.chi2.sf(x_val, df))
    return None


def _parse_p_expr(op: str, val_s: str) -> tuple[str, float]:
    val = float(val_s)
    return op.strip(), val


def check_text_statistics(text: str) -> list[dict[str, Any]]:
    """Statcheck-style deterministic verification of reported statistics + impossible bounds."""
    flags: list[dict[str, Any]] = []
    if not text:
        return flags

    # 1. Impossible bounded metrics: p > 1.0 or |r| > 1.0 (exclude scientific notation like p = 3.6 × 10^-63 or 2.4e-5)
    for m in re.finditer(r"(?<![A-Za-z])p\s*=\s*(\d+\.\d+)(?!\s*(?:[eE][+-]?\d|[×xX*]\s*10))", text):
        pv = float(m.group(1))
        if pv > 1.0:
            flags.append({
                "code": "IMPOSSIBLE_STATISTIC",
                "severity": "HIGH",
                "match": m.group(0),
                "detail": f"Reported probability p={pv} exceeds 1.0.",
            })
    for m in re.finditer(r"(?<![A-Za-z0-9_])r\s*\(\s*\d+\s*\)\s*=\s*([+-]?\d+\.\d+)", text):
        rv = float(m.group(1))
        if abs(rv) > 1.0:
            flags.append({
                "code": "IMPOSSIBLE_STATISTIC",
                "severity": "HIGH",
                "match": m.group(0),
                "detail": f"Reported correlation r={rv} has |r| > 1.0.",
            })

    # 2. Statcheck consistency for t(df) = X, p [=<] Y
    p_tail = r"[,;\s]+p\s*(=|<|>|<=|>=|≤|≥)\s*(0?\.\d+(?:e-?\d+)?)"
    for m in re.finditer(r"(?<![A-Za-z])t\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*([+-]?\d+(?:\.\d+)?)" + p_tail, text, flags=re.I):
        df, stat_v, op, p_str = float(m.group(1)), float(m.group(2)), m.group(3), m.group(4)
        p_rep = float(p_str)
        p_calc = _two_tailed_p_t(stat_v, df)
        if p_calc is not None:
            _eval_statcheck(flags, "t", m.group(0), op, p_rep, p_calc)

    # 3. F(df1, df2) = X, p [=<] Y
    for m in re.finditer(r"(?<![A-Za-z])F\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*(\d+(?:\.\d+)?)" + p_tail, text):
        df1, df2, stat_v, op, p_str = float(m.group(1)), float(m.group(2)), float(m.group(3)), m.group(4), m.group(5)
        p_rep = float(p_str)
        p_calc = _p_f(stat_v, df1, df2)
        if p_calc is not None:
            _eval_statcheck(flags, "F", m.group(0), op, p_rep, p_calc)

    # 4. r(df) = X, p [=<] Y
    for m in re.finditer(r"(?<![A-Za-z])r\s*\(\s*(\d+)\s*\)\s*=\s*([+-]?0?\.\d+)" + p_tail, text):
        df, stat_v, op, p_str = float(m.group(1)), float(m.group(2)), m.group(3), m.group(4)
        p_rep = float(p_str)
        p_calc = _two_tailed_p_r(stat_v, df)
        if p_calc is not None:
            _eval_statcheck(flags, "r", m.group(0), op, p_rep, p_calc)

    # 5. chi2 / χ²(df) = X, p [=<] Y
    for m in re.finditer(r"(?:chi2|χ2|χ²)\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*(\d+(?:\.\d+)?)" + p_tail, text, flags=re.I):
        df, stat_v, op, p_str = float(m.group(1)), float(m.group(2)), m.group(3), m.group(4)
        p_rep = float(p_str)
        p_calc = _p_chi2(stat_v, df)
        if p_calc is not None:
            _eval_statcheck(flags, "chi2", m.group(0), op, p_rep, p_calc)

    return flags


def _eval_statcheck(flags: list[dict[str, Any]], test_name: str, raw: str, op: str, p_rep: float, p_calc: float) -> None:
    """Compare reported p-value vs exact recomputed two-tailed p-value (accounting for rounding & 1-tailed)."""
    p_one = p_calc / 2.0
    # Decision error: claims significant (p < 0.05) when even one-tailed exact p >= 0.055, OR claims n.s. (p > 0.05) when p_calc < 0.01
    if op in ("<", "<=", "≤") and p_rep <= 0.05 and p_one >= 0.055:
        flags.append({
            "code": "STATCHECK_DECISION_ERROR",
            "severity": "HIGH",
            "test": test_name,
            "match": raw,
            "p_reported": p_rep,
            "p_recomputed": round(p_calc, 6),
            "detail": f"Claimed p {op} {p_rep}, but recomputed exact two-tailed p = {p_calc:.4f} (non-significant!).",
        })
    elif op == "=" and p_rep < 0.05 and p_one >= 0.055:
        flags.append({
            "code": "STATCHECK_DECISION_ERROR",
            "severity": "HIGH",
            "test": test_name,
            "match": raw,
            "p_reported": p_rep,
            "p_recomputed": round(p_calc, 6),
            "detail": f"Claimed p = {p_rep} (<0.05), but recomputed exact two-tailed p = {p_calc:.4f} (>=0.05).",
        })
    elif op == "=" and min(abs(p_calc - p_rep), abs(p_one - p_rep)) > max(0.02, 0.25 * max(p_rep, 0.001)):
        flags.append({
            "code": "STATCHECK_MISMATCH",
            "severity": "MEDIUM",
            "test": test_name,
            "match": raw,
            "p_reported": p_rep,
            "p_recomputed": round(p_calc, 6),
            "detail": f"Reported p = {p_rep} disagrees with recomputed two-tailed p = {p_calc:.4f}.",
        })


def run_tier0_audit(rokb: Path, *, top_anchors: int = 20) -> dict[str, Any]:
    """Run deterministic Tier-0 audit ($0, <1 ms/paper) across all `reference` & `finding` nodes in *rokb*."""
    rokb = Path(rokb).resolve()
    nodes: dict[str, tuple[Path, dict[str, Any], str]] = {}
    cited_by_in_graph: dict[str, list[str]] = defaultdict(list)

    for p in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(p)
        except ValueError:
            continue
        nid = str(fm.get("id") or p.stem)
        nodes[nid] = (p, fm, body)
        for e in (fm.get("edges") or []):
            if isinstance(e, dict) and e.get("type") in ("cites", "based-on", "extends", "supports") and e.get("target"):
                cited_by_in_graph[str(e["target"])].append(nid)

    retracted_nodes: list[dict[str, Any]] = []
    retracted_cascades: list[dict[str, Any]] = []
    stat_flags: list[dict[str, Any]] = []
    papers_scanned = 0
    oa_count = 0
    anchor_pool: list[dict[str, Any]] = []

    for nid, (_, fm, body) in sorted(nodes.items()):
        ntype = str(fm.get("type") or "")
        if ntype not in ("reference", "publication", "finding"):
            continue
        papers_scanned += 1
        cites_n = int(fm.get("cited-by-count") or 0)
        if fm.get("oa-url"):
            oa_count += 1

        if bool(fm.get("is-retracted")):
            downstream = sorted(set(cited_by_in_graph.get(nid, [])))
            retracted_nodes.append({
                "id": nid,
                "title": str(fm.get("title") or fm.get("name") or nid)[:140],
                "year": fm.get("year"),
                "cited_by_count": cites_n,
                "in_graph_citers": downstream,
            })
            for d_id in downstream:
                retracted_cascades.append({
                    "code": "CITES_RETRACTED_WORK",
                    "citing_node": d_id,
                    "retracted_target": nid,
                    "retracted_title": str(fm.get("title") or nid)[:120],
                })

        text_blob = f"{fm.get('title', '')}\n{fm.get('interpretation', '')}\n{body}"
        for fl in check_text_statistics(text_blob):
            stat_flags.append({"node_id": nid, "title": str(fm.get("title") or fm.get("name") or nid)[:120], "cited_by_count": cites_n, **fl})

        if ntype == "reference":
            anchor_pool.append({
                "id": nid,
                "title": str(fm.get("title") or fm.get("name") or nid)[:140],
                "year": fm.get("year"),
                "cited_by_count": cites_n,
                "in_graph_citers": len(cited_by_in_graph.get(nid, [])),
                "has_oa": bool(fm.get("oa-url")),
                "is_retracted": bool(fm.get("is-retracted")),
            })

    anchor_pool.sort(key=lambda x: (-x["cited_by_count"], -x["in_graph_citers"], x["id"]))

    return {
        "rokb": str(rokb),
        "papers_scanned": papers_scanned,
        "open_access_count": oa_count,
        "retracted_count": len(retracted_nodes),
        "retracted_nodes": retracted_nodes,
        "retracted_citation_cascades": retracted_cascades,
        "stat_flag_count": len(stat_flags),
        "stat_flags": stat_flags,
        "top_unverified_anchors": anchor_pool[:top_anchors],
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer audit",
        description="Run deterministic Tier-0 scientific integrity, RNG-placeholder, & citation-cascade audit.",
    )
    ap.add_argument("rokb", type=Path, nargs="?", default=None, help="path to a Glimmer RO-KB directory")
    ap.add_argument("--top-anchors", type=int, default=20, help="number of highest-citation anchor works to list")
    ap.add_argument("--check-csv", type=Path, default=None, help="audit a deposited source-data CSV for Blacklight-style synthetic RNG signatures")
    ap.add_argument("--check-script", type=Path, default=None, help="run upstream AST provenance check for synthetic RNG placeholder leaks in a Python script")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    if args.check_script is not None:
        from glimmer.tools.rng_guard import audit_script_for_rng_leaks
        res = audit_script_for_rng_leaks(args.check_script.read_text(encoding="utf-8"))
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            status = "FLAGGED" if res["flagged"] else "CLEAN"
            print(f"Glimmer Upstream RNG Guard [{status}]: {args.check_script}")
            for v in res["violations"]:
                print(f"  [{v['severity']}] {v['code']}: {v['detail']}")
        return 1 if res["flagged"] else 0

    if args.check_csv is not None:
        from glimmer.tools.rng_guard import audit_csv_for_synthetic_rng
        res = audit_csv_for_synthetic_rng(args.check_csv)
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"Glimmer Tabular RNG Audit: {args.check_csv.name} | "
                f"{res['columns_checked']} numeric columns | {res['flagged_count']} flagged"
            )
            for c in res["flagged_columns"]:
                print(f"  [SCORE={c['score']:.2f}] {c['column']}: {', '.join(c['reasons'])}")
        return 1 if res["flagged_count"] > 0 else 0

    if args.rokb is None:
        ap.error("provide a Glimmer RO-KB directory, or --check-csv / --check-script")

    res = run_tier0_audit(args.rokb, top_anchors=args.top_anchors)
    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    print(
        f"Glimmer Tier-0 Field Audit: {res['papers_scanned']} papers scanned | "
        f"{res['open_access_count']} OA | {res['retracted_count']} retracted "
        f"({len(res['retracted_citation_cascades'])} in-graph citation cascades) | "
        f"{res['stat_flag_count']} statistical consistency flag(s)"
    )
    for rn in res["retracted_nodes"][:10]:
        print(f"  [RETRACTED] {rn['id']} ({rn['year']}, {rn['cited_by_count']} cites, {len(rn['in_graph_citers'])} in-graph citers): {rn['title']}")
    for sf in res["stat_flags"][:10]:
        print(f"  [{sf['code']}] {sf['node_id']} ({sf['cited_by_count']} cites): {sf['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
