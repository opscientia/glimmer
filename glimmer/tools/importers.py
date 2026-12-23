#!/usr/bin/env python3
"""Canonical OpenNeuro (BIDS/DataLad) & DANDI (NWB/DataLad) importers for Glimmer RO-KBs.

Pulls authentic metadata (DOIs, licenses, exact DataLad clone URLs, upstream Git commit SHAs,
species, modalities, and subject/file counts) directly from official archive APIs without
downloading bulky binaries (`0 bytes` materialized until an execution worker calls `datalad get`).

Usage:
  glimmer import openneuro <rokb> ds003020 ds004798 ...
  glimmer import openneuro <rokb> --top 50
  glimmer import dandi <rokb> 000128 000623 ...
  glimmer import dandi <rokb> --top 80
  glimmer import catalog <rokb> --manifest manifest.json
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

from glimmer.tools.sync import (
    _utc_now_iso,
    _write_md_sidecar,
    compute_body_hash,
    sync_rokb,
)
from glimmer.tools.validate import iter_sidecar_paths, read_sidecar

OPENNEURO_GRAPHQL = "https://openneuro.org/crn/graphql"
DANDI_API = "https://api.dandiarchive.org/api"
USER_AGENT = "glimmer-rokb/0.9.1 (+https://github.com/opscientia/glimmer)"

_PII_SUB_RE = re.compile(r"\bsub-(?:[0-9]{4,}|[A-Za-z][0-9]{3,})\b")

METHOD_DEFS: dict[str, dict[str, str]] = {
    "method-openneuro-bids-archive": {
        "name": "OpenNeuro Canonical BIDS/DataLad Publication",
        "tool": "openneuro-datalad",
        "version": "1.0",
        "description": "Canonical BIDS dataset publication and DataLad/git-annex versioning via OpenNeuro.",
    },
    "method-dandi-nwb-archive": {
        "name": "DANDI Archive Canonical NWB/DataLad Publication",
        "tool": "dandi-datalad",
        "version": "1.0",
        "description": "Canonical NWB dandiset publication and DataLad/git-annex versioning via DANDI Archive.",
    },
}

STANDARD_DEFS: dict[str, dict[str, str]] = {
    "standard-bids": {
        "name": "Brain Imaging Data Structure (BIDS)",
        "standard-class": "spec",
        "version": "1.9.0",
        "upstream-url": "https://bids-specification.readthedocs.io/",
        "description": "Community standard for organizing and describing neuroimaging and behavioral datasets.",
    },
    "standard-nwb": {
        "name": "Neurodata Without Borders (NWB)",
        "standard-class": "spec",
        "version": "2.7.0",
        "upstream-url": "https://www.nwb.org/",
        "description": "Data standard for neurophysiology (intracortical spiking, LFP, ECoG, sEEG, optical physiology).",
    },
}

INSTRUMENT_DEFS: dict[str, dict[str, str]] = {
    "instrument-mri-fmri": {
        "name": "Magnetic Resonance Imaging (fMRI / sMRI / dMRI)",
        "instrument-kind": "scanner",
        "description": "Whole-brain functional, structural, and diffusion MRI acquisition systems.",
    },
    "instrument-intracranial-ieeg": {
        "name": "Intracranial Electrophysiology (ECoG / sEEG / DBS)",
        "instrument-kind": "device",
        "description": "Cortical surface electrocorticography (ECoG), stereo-EEG (sEEG), and deep-brain recording leads.",
    },
    "instrument-intracortical-spiking": {
        "name": "Intracortical Microelectrode Arrays (Utah Array / MEA / Neuropixels)",
        "instrument-kind": "device",
        "description": "High-density penetrating microelectrode arrays and silicon probes recording single-unit spiking and LFP.",
    },
    "instrument-scalp-meeg": {
        "name": "Non-Invasive Electrophysiology (EEG / MEG)",
        "instrument-kind": "device",
        "description": "Scalp electroencephalography (EEG) and magnetoencephalography (MEG) recording arrays.",
    },
    "instrument-optical-neuro": {
        "name": "Optical Neurophysiology (Calcium Imaging / fNIRS / Microscopy)",
        "instrument-kind": "device",
        "description": "Two-photon/one-photon optical physiology, fNIRS, and high-resolution microscopy systems.",
    },
    "instrument-electrophysiology-general": {
        "name": "General Electrophysiology & Neural Recording",
        "instrument-kind": "device",
        "description": "Multi-modal neurophysiological acquisition instrument.",
    },
}


def _sanitize_text(text: Any, max_len: int = 800) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    s = _PII_SUB_RE.sub("sub-REDACTED", s)
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def _http_json(url: str, *, payload: Optional[dict] = None, timeout: float = 20.0) -> Any:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _infer_instruments_from_openneuro(modalities: list[str], name: str) -> list[str]:
    low = {str(m).lower() for m in modalities}
    nl = name.lower()
    out: list[str] = []
    if any(k in low for k in ("mri", "fmri", "bold", "dwi", "anat", "pet")) or "fmri" in nl or "mri" in nl:
        out.append("instrument-mri-fmri")
    if any(k in low for k in ("ieeg", "ecog", "seeg")) or any(k in nl for k in ("ieeg", "ecog", "seeg", "intracranial")):
        out.append("instrument-intracranial-ieeg")
    if any(k in low for k in ("eeg", "meg")):
        out.append("instrument-scalp-meeg")
    if any(k in low for k in ("nirs", "microscopy")):
        out.append("instrument-optical-neuro")
    return out or ["instrument-mri-fmri"]


def _infer_instruments_from_dandi(approaches: list[str], techniques: list[str], name: str, desc: str) -> list[str]:
    blob = " ".join(approaches + techniques + [name, desc]).lower()
    out: list[str] = []
    if any(k in blob for k in ("utah", "neuropixel", "spike", "single-unit", "single unit", "microelectrode", "tetrode", "silicon probe", "m1", "pmd")):
        out.append("instrument-intracortical-spiking")
    if any(k in blob for k in ("ieeg", "ecog", "seeg", "intracranial", "dbs", "stereo-eeg", "epilepsy")):
        out.append("instrument-intracranial-ieeg")
    if any(k in blob for k in ("fmri", "mri", "diffusion mri")):
        out.append("instrument-mri-fmri")
    if any(k in blob for k in ("two-photon", "2-photon", "calcium", "optical", "microscop", "imaging approach")):
        out.append("instrument-optical-neuro")
    if any(k in blob for k in ("scalp eeg", "meg")):
        out.append("instrument-scalp-meeg")
    return out or ["instrument-electrophysiology-general"]


_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>|,;\\]+")
_CODE_RE = re.compile(r"https?://(?:www\.)?(?:github|gitlab)\.com/[\w.-]+/[\w.-]+")


def _dois(text: str) -> list[str]:
    found = []
    for raw in _DOI_RE.findall(text):
        doi = re.sub(r"(?:[?#].*|[/.](?:full|abstract|pdf|full-text)(?:\.pdf)?/?)$", "", raw, flags=re.I).rstrip(".:/")
        while doi.endswith((")", "]", "}")) and doi.count("([{"[")]}".index(doi[-1])]) < doi.count(doi[-1]):
            doi = doi[:-1].rstrip(".:")
        # bioRxiv/medRxiv URLs append a version that is not part of the DOI
        found.append(re.sub(r"^(10\.(?:1101|64898)/.+?)v\d+$", r"\1", doi.lower()))
    return list(dict.fromkeys(found))


def _repos(text: str) -> list[str]:
    urls = (re.sub(r"(\.git)?[.]*$", "", u) for u in _CODE_RE.findall(text))
    return list(dict.fromkeys(urls))


_CC_LICENSE_RE = re.compile(r"CC[ -]BY(?:-NC)?(?:-SA|-ND)?[ -][1-4]\.0", re.I)
_SPDX_ALIASES = {"cc0": "CC0-1.0", "cc0-1.0": "CC0-1.0", "cc0 1.0": "CC0-1.0", "pddl": "PDDL-1.0", "pddl-1.0": "PDDL-1.0", "cc0 1.0 universal": "CC0-1.0"}
_SPDX_ALIASES |= {i.lower(): i for i in ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ODbL-1.0", "ODC-By-1.0",
                                         "MPL-2.0", "GPL-2.0-only", "GPL-3.0-only", "GPL-3.0-or-later", "LGPL-3.0-only")}


def _license_fields(stated: list[str]) -> dict[str, Any]:
    """Map stated licenses to SPDX identifiers. Missing or unfamiliar text is reported, never guessed."""
    texts = [t for t in (re.sub(r"^spdx:", "", str(x).strip(), flags=re.I) for x in stated if x) if t]
    if not texts:
        return {"license": None, "license_status": "missing"}
    ids = [_SPDX_ALIASES.get(t.lower()) or (re.sub(r"\s+", "-", t.upper()) if _CC_LICENSE_RE.fullmatch(t) else None) for t in texts]
    if not all(ids):
        return {"license": ", ".join(texts), "license_status": "unrecognized"}
    fields = {"license": ", ".join(ids), "license_status": "recognized"}
    if len(ids) == 1:
        fields["license_url"] = f"https://spdx.org/licenses/{ids[0]}.html"
    return fields


def _openneuro_links(desc: dict, own_doi: str) -> dict[str, Any]:
    """Links the authors listed. OpenNeuro does not say how each one relates to the data."""
    refs = desc.get("ReferencesAndLinks") or []
    text = " \n".join([*(str(r) for r in (refs if isinstance(refs, list) else [refs])), str(desc.get("HowToAcknowledge") or "")])
    own = set(_dois(own_doi))
    return {
        "related_publications": [{"doi": d, "relation": "unspecified"} for d in _dois(text) if d not in own and not d.startswith("10.18112/")],
        "related_code": [{"url": u, "relation": "unspecified"} for u in _repos(text)],
    }


def _dandi_links(resources: Any, own_doi: str) -> dict[str, Any]:
    """Links the authors listed, keeping DANDI's relation (e.g. IsDescribedBy)."""
    own, pubs, code = set(_dois(own_doi)), {}, {}
    for res in resources or []:
        if not isinstance(res, dict):
            continue
        text = f"{res.get('identifier') or ''} \n{res.get('url') or ''}"
        relation = str(res.get("relation") or "unspecified").replace("dcite:", "")
        for u in _repos(text):
            code.setdefault(u, relation)
        for d in _dois(text):
            if d not in own and not d.startswith("10.48324/"):
                pubs.setdefault(d, relation)
    return {
        "related_publications": [{"doi": d, "relation": r} for d, r in pubs.items()],
        "related_code": [{"url": u, "relation": r} for u, r in code.items()],
    }


def fetch_openneuro_dataset(
    dataset_id: str,
    *,
    http_get_json: Callable[..., Any] = _http_json,
) -> dict[str, Any]:
    ds_id = dataset_id.strip()
    if not re.fullmatch(r"ds[0-9]{6}", ds_id):
        raise ValueError(f"Invalid OpenNeuro dataset ID `{dataset_id}` (expected dsXXXXXX)")
    query = """
    query($id: ID!) {
      dataset(id: $id) {
        id
        latestSnapshot {
          tag
          created
          hexsha
          description { Name License Authors DatasetDOI Funding ReferencesAndLinks HowToAcknowledge }
          summary { modalities secondaryModalities sessions subjects tasks totalFiles size dataProcessed }
        }
      }
    }
    """
    resp = http_get_json(OPENNEURO_GRAPHQL, payload={"query": query, "variables": {"id": ds_id}})
    ds = ((resp or {}).get("data") or {}).get("dataset")
    if not ds or not ds.get("latestSnapshot"):
        raise LookupError(f"OpenNeuro dataset `{ds_id}` not found or has no published snapshot")
    snap = ds["latestSnapshot"]
    desc = snap.get("description") or {}
    summ = snap.get("summary") or {}

    name = _sanitize_text(desc.get("Name") or f"OpenNeuro {ds_id}", max_len=240)
    modalities = [str(m) for m in (summ.get("modalities") or []) if m]
    secondary_modalities = [str(m) for m in (summ.get("secondaryModalities") or []) if m]
    subjects = summ.get("subjects") or []
    sessions = summ.get("sessions") or []
    tasks = [str(t) for t in (summ.get("tasks") or []) if t]
    data_processed = bool(summ.get("dataProcessed")) if summ.get("dataProcessed") is not None else None
    authors = [str(a) for a in (desc.get("Authors") or []) if a]
    doi = str(desc.get("DatasetDOI") or f"doi:10.18112/openneuro.{ds_id}.v{snap.get('tag', '1.0.0')}").strip()
    hexsha = str(snap.get("hexsha") or "").strip()
    tag = str(snap.get("tag") or "latest").strip()
    n_subjects = len(subjects) if isinstance(subjects, list) else (int(subjects) if subjects else 0)

    return {
        "source": "openneuro",
        "archive_id": ds_id,
        "node_id": f"dataset-openneuro-{ds_id.lower()}",
        "name": f"{name} ({ds_id})",
        "description": _sanitize_text(
            f"Canonical OpenNeuro BIDS dataset {ds_id} (v{tag}). Modalities: {', '.join(modalities) or 'neuroimaging'}. "
            f"Subjects: {n_subjects}; Files: {summ.get('totalFiles') or 0}.",
            max_len=500,
        ),
        "standard": "standard-bids",
        "instruments": _infer_instruments_from_openneuro(modalities, name),
        "datalad_url": f"https://github.com/OpenNeuroDatasets/{ds_id}.git",
        "web_url": f"https://openneuro.org/datasets/{ds_id}",
        "relative_path": ds_id,
        "commit_sha": hexsha if re.fullmatch(r"[0-9a-fA-F]{40}", hexsha) else None,
        "doi": doi,
        "version": tag,
        "created_remote": snap.get("created"),
        "n_subjects": n_subjects,
        "n_sessions": len(sessions) if isinstance(sessions, list) else 0,
        "n_files": int(summ.get("totalFiles") or 0),
        "size_bytes": int(summ.get("size") or 0),
        "modalities": modalities,
        "secondary_modalities": secondary_modalities,
        "data_processed": data_processed,
        "species": ["Homo sapiens"],
        "tasks": tasks[:20],
        "authors": authors[:12],
        **_license_fields([desc.get("License")]),
        **_openneuro_links(desc, doi),
    }


def list_openneuro_dataset_ids(
    limit: int = 50,
    *,
    http_get_json: Callable[..., Any] = _http_json,
) -> list[str]:
    ids: list[str] = []
    cursor: Optional[str] = None
    query = """
    query($first: Int!, $after: String) {
      datasets(first: $first, after: $after, orderBy: { views: descending }) {
        edges {
          cursor
          node { id latestSnapshot { tag } }
        }
        pageInfo { hasNextPage endCursor }
      }
    }
    """
    while len(ids) < limit:
        batch = min(50, limit - len(ids) + 10)
        resp = http_get_json(OPENNEURO_GRAPHQL, payload={"query": query, "variables": {"first": batch, "after": cursor}})
        conn = ((resp or {}).get("data") or {}).get("datasets") or {}
        edges = conn.get("edges") or []
        if not edges:
            break
        for edge in edges:
            node = (edge or {}).get("node") or {}
            ds_id = node.get("id")
            if ds_id and node.get("latestSnapshot") and ds_id not in ids:
                ids.append(str(ds_id))
                if len(ids) >= limit:
                    break
        pi = conn.get("pageInfo") or {}
        if not pi.get("hasNextPage") or not pi.get("endCursor"):
            break
        cursor = pi["endCursor"]
    return ids[:limit]


def fetch_dandi_dandiset(
    dandiset_id: str,
    *,
    http_get_json: Callable[..., Any] = _http_json,
) -> dict[str, Any]:
    clean = re.sub(r"^dandi:", "", dandiset_id.strip(), flags=re.I)
    if not re.fullmatch(r"[0-9]{6}", clean):
        raise ValueError(f"Invalid DANDI identifier `{dandiset_id}` (expected 6 digits, e.g. 000128)")

    meta_root = http_get_json(f"{DANDI_API}/dandisets/{clean}/")
    pub = meta_root.get("most_recent_published_version")
    draft = meta_root.get("draft_version")
    chosen = pub or draft
    if not chosen or not chosen.get("version"):
        raise LookupError(f"DANDI dandiset `{clean}` has no accessible version")
    ver = str(chosen["version"])
    detail = http_get_json(f"{DANDI_API}/dandisets/{clean}/versions/{ver}/")

    asum = detail.get("assetsSummary") or {}
    species = [
        str(s.get("name"))
        for s in (asum.get("species") or [])
        if isinstance(s, dict) and s.get("name")
    ]
    approaches = [
        str(a.get("name"))
        for a in (asum.get("approach") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    techniques = [
        str(t.get("name"))
        for t in (asum.get("measurementTechnique") or [])
        if isinstance(t, dict) and t.get("name")
    ]
    standards_raw = [
        str(s.get("name"))
        for s in (asum.get("dataStandard") or [])
        if isinstance(s, dict) and s.get("name")
    ]
    is_bids = any("bids" in s.lower() for s in standards_raw) and not any("nwb" in s.lower() for s in standards_raw)
    std_id = "standard-bids" if is_bids else "standard-nwb"

    name = _sanitize_text(detail.get("name") or f"DANDI:{clean}", max_len=240)
    raw_desc = _sanitize_text(detail.get("description") or "", max_len=500)
    lics = detail.get("license") or []
    doi = str(detail.get("doi") or f"https://dandiarchive.org/dandiset/{clean}/{ver}").strip()
    n_subjects = int(asum.get("numberOfSubjects") or 0)
    n_files = int(asum.get("numberOfFiles") or chosen.get("asset_count") or 0)
    size_bytes = int(asum.get("numberOfBytes") or chosen.get("size") or 0)
    authors = [
        str(c.get("name"))
        for c in (detail.get("contributor") or [])
        if isinstance(c, dict) and c.get("name")
    ]

    return {
        "source": "dandi",
        "archive_id": f"DANDI:{clean}",
        "node_id": f"dataset-dandi-{clean}",
        "name": f"{name} (DANDI:{clean})",
        "description": raw_desc or _sanitize_text(
            f"Canonical DANDI Archive NWB dandiset {clean} (v{ver}). Species: {', '.join(species) or 'unspecified'}.",
            max_len=500,
        ),
        "standard": std_id,
        "instruments": _infer_instruments_from_dandi(approaches, techniques, name, raw_desc),
        "datalad_url": f"https://github.com/dandi/dandisets/{clean}.git",
        "web_url": f"https://dandiarchive.org/dandiset/{clean}/{ver}",
        "relative_path": f"dandisets/{clean}",
        "commit_sha": None,
        "doi": doi,
        "version": ver,
        "created_remote": detail.get("dateCreated") or chosen.get("created"),
        "n_subjects": n_subjects,
        "n_sessions": 0,
        "n_files": n_files,
        "size_bytes": size_bytes,
        "modalities": approaches or techniques or ["neurophysiology"],
        "species": species or ["unspecified"],
        "tasks": techniques[:12],
        "authors": authors[:12],
        **_license_fields(lics if isinstance(lics, list) else [lics]),
        **_dandi_links(detail.get("relatedResource"), doi),
    }


def list_dandi_dandiset_ids(
    limit: int = 80,
    *,
    http_get_json: Callable[..., Any] = _http_json,
) -> list[str]:
    ids: list[str] = []
    url: Optional[str] = f"{DANDI_API}/dandisets/?page_size=100&ordering=-modified&draft=false&empty=false"
    while url and len(ids) < limit:
        resp = http_get_json(url)
        for item in (resp.get("results") or []):
            ident = item.get("identifier")
            if ident and ident not in ids:
                ids.append(str(ident))
                if len(ids) >= limit:
                    break
        url = resp.get("next")
    return ids[:limit]


def _ensure_hub_node(rokb: Path, subdir: str, node_id: str, node_type: str, extra: dict[str, Any], now_iso: str, existing_ids: set[str]) -> None:
    if node_id in existing_ids:
        return
    out_dir = rokb / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    fm: dict[str, Any] = {
        "id": node_id,
        "type": node_type,
        "name": extra["name"],
        "created": now_iso,
        "modified": now_iso,
    }
    for k, v in extra.items():
        if k != "name" and v is not None:
            fm[k] = v
    body = f"\n# {extra['name']}\n\n{extra.get('description', '')}\n"
    fm["provenance-hash"] = compute_body_hash(body)
    _write_md_sidecar(out_dir / f"{node_id}.md", fm, body)
    existing_ids.add(node_id)


def import_records_into_rokb(
    rokb: Path,
    records: list[dict[str, Any]],
    *,
    custody_tier: str = "open-public",
    sync: bool = True,
) -> dict[str, Any]:
    """Write/update canonical dataset sidecars + standard/instrument hubs into *rokb* and run `glimmer sync`."""
    rokb = Path(rokb).resolve()
    now_iso = _utc_now_iso()

    existing_ids: set[str] = set()
    program_path: Optional[Path] = None
    program_fm: Optional[dict] = None
    program_body: str = ""
    for p in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(p)
        except ValueError:
            continue
        nid = fm.get("id")
        if nid:
            existing_ids.add(str(nid))
            if fm.get("type") == "program" and program_path is None:
                program_path, program_fm, program_body = p, fm, body

    ds_dir = rokb / "datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    imported_ids: list[str] = []

    for rec in records:
        std_id = rec["standard"]
        if std_id in STANDARD_DEFS:
            _ensure_hub_node(rokb, "standards", std_id, "standard", STANDARD_DEFS[std_id], now_iso, existing_ids)
        meth_id = "method-openneuro-bids-archive" if rec["source"] == "openneuro" else "method-dandi-nwb-archive"
        _ensure_hub_node(rokb, "methods", meth_id, "method", METHOD_DEFS[meth_id], now_iso, existing_ids)
        inst_ids = rec.get("instruments") or []
        for iid in inst_ids:
            if iid in INSTRUMENT_DEFS:
                _ensure_hub_node(rokb, "instruments", iid, "instrument", INSTRUMENT_DEFS[iid], now_iso, existing_ids)

        nid = rec["node_id"]
        edges = [
            {"type": "produced-by", "target": meth_id},
            {"type": "conforms-to", "target": std_id},
        ] + [
            {"type": "acquired-with", "target": iid} for iid in inst_ids if iid in INSTRUMENT_DEFS
        ]
        fm: dict[str, Any] = {
            "id": nid,
            "type": "dataset",
            "name": rec["name"],
            "created": now_iso,
            "modified": now_iso,
            "description": rec["description"],
            "modality": ", ".join(rec.get("modalities") or [])[:120] or "neuroscience",
            "access": custody_tier,
            "datalad-superdataset": rec["datalad_url"],
            "datalad-relative-path": rec["relative_path"],
            "data-remote": [rec["datalad_url"], rec["web_url"]],
            "data-provenance": rec["doi"],
            "data-liveness": "remote-datalad",
            "metrics": {
                "archive": rec["source"],
                "archive_id": rec["archive_id"],
                "version": rec["version"],
                "doi": rec["doi"],
                **{k: rec[k] for k in ("license", "license_status", "license_url") if k in rec},
                "custody_tier": custody_tier,
                "n_subjects": int(rec.get("n_subjects") or 0),
                "n_sessions": int(rec.get("n_sessions") or 0),
                "n_files": int(rec.get("n_files") or 0),
                "size_bytes": int(rec.get("size_bytes") or 0),
                "species": rec.get("species") or [],
                "modalities": rec.get("modalities") or [],
                "secondary_modalities": rec.get("secondary_modalities") or [],
                "tasks": rec.get("tasks") or [],
                **{k: rec[k] for k in ("related_publications", "related_code") if rec.get(k)},
            },
            "edges": edges,
        }
        if rec["source"] == "openneuro":
            fm["bids"] = {
                "modalities": rec.get("modalities") or [],
                "secondary_modalities": rec.get("secondary_modalities") or [],
                "tasks": rec.get("tasks") or [],
                "n_subjects": int(rec.get("n_subjects") or 0),
                "n_sessions": int(rec.get("n_sessions") or 0),
                "data_processed": rec.get("data_processed"),
            }
        if rec.get("n_subjects"):
            fm["cohort-n"] = int(rec["n_subjects"])
        if rec.get("commit_sha"):
            fm["datalad-commit-sha"] = rec["commit_sha"]

        size_gb = round(int(rec.get("size_bytes") or 0) / (1024 ** 3), 2)
        body = (
            f"\n# {rec['name']}\n\n"
            f"{rec['description']}\n\n"
            f"- **Canonical Archive:** `{rec['source']}` (`{rec['archive_id']}`, v`{rec['version']}`)\n"
            f"- **DOI / Provenance:** `{rec['doi']}`\n"
            f"- **License:** {rec['license'] or 'not stated by the archive'} | **Custody Tier:** `{custody_tier}`\n"
            f"- **DataLad Clone URL:** `{rec['datalad_url']}`\n"
            f"- **Scale:** `{int(rec.get('n_subjects') or 0)}` subjects · `{int(rec.get('n_files') or 0)}` files · `{size_gb} GB` (zero-download annex pointer)\n"
            f"- **Species:** {', '.join(rec.get('species') or ['unspecified'])}\n"
            f"- **Modalities:** {', '.join(rec.get('modalities') or ['unspecified'])}\n"
        )
        fm["provenance-hash"] = compute_body_hash(body)
        _write_md_sidecar(ds_dir / f"{nid}.md", fm, body)
        existing_ids.add(nid)
        imported_ids.append(nid)

    if program_path is not None and program_fm is not None and imported_ids:
        p_edges = list(program_fm.get("edges") or [])
        seen_e = {(e.get("type"), e.get("target")) for e in p_edges if isinstance(e, dict)}
        for nid in imported_ids:
            if ("includes-dataset", nid) not in seen_e:
                p_edges.append({"type": "includes-dataset", "target": nid})
                seen_e.add(("includes-dataset", nid))
        program_fm["edges"] = p_edges
        program_fm["modified"] = now_iso
        program_fm["provenance-hash"] = compute_body_hash(program_body)
        _write_md_sidecar(program_path, program_fm, program_body)

    sync_res = sync_rokb(rokb, check=False) if sync else {"errors": [], "warnings": []}
    return {
        "rokb": str(rokb),
        "imported-count": len(imported_ids),
        "imported-ids": imported_ids,
        "sync-errors": sync_res["errors"],
        "sync-warnings": sync_res["warnings"],
    }


def fetch_batch(
    openneuro_ids: list[str],
    dandi_ids: list[str],
    *,
    max_workers: int = 12,
    http_get_json: Callable[..., Any] = _http_json,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    records: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    tasks: list[tuple[str, str]] = [("openneuro", i) for i in openneuro_ids] + [("dandi", i) for i in dandi_ids]

    def _run_one(kind: str, ident: str) -> dict[str, Any]:
        if kind == "openneuro":
            return fetch_openneuro_dataset(ident, http_get_json=http_get_json)
        return fetch_dandi_dandiset(ident, http_get_json=http_get_json)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(_run_one, kind, ident): (kind, ident) for kind, ident in tasks}
        for fut in as_completed(futs):
            kind, ident = futs[fut]
            try:
                records.append(fut.result())
            except Exception as exc:
                failures.append({"source": kind, "id": ident, "error": str(exc)})
    records.sort(key=lambda r: r["node_id"])
    return records, failures


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer import",
        description="Import canonical DataLad-native datasets from OpenNeuro (BIDS) and DANDI Archive (NWB) into a Glimmer RO-KB.",
    )
    sub = ap.add_subparsers(dest="source", required=True)

    p_on = sub.add_parser("openneuro", help="import one or more OpenNeuro BIDS datasets (e.g. ds003020)")
    p_on.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_on.add_argument("ids", nargs="*", help="OpenNeuro dataset IDs (dsXXXXXX)")
    p_on.add_argument("--top", type=int, default=0, help="also fetch top N most-viewed OpenNeuro datasets")
    p_on.add_argument("--custody", default="open-public", help="custody tier label (default: open-public)")
    p_on.add_argument("--workers", type=int, default=12)
    p_on.add_argument("--json", action="store_true", dest="as_json")

    p_da = sub.add_parser("dandi", help="import one or more DANDI Archive NWB dandisets (e.g. 000128)")
    p_da.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_da.add_argument("ids", nargs="*", help="DANDI identifiers (e.g. 000128 or DANDI:000128)")
    p_da.add_argument("--top", type=int, default=0, help="also fetch top N published DANDI dandisets")
    p_da.add_argument("--custody", default="open-public", help="custody tier label (default: open-public)")
    p_da.add_argument("--workers", type=int, default=12)
    p_da.add_argument("--json", action="store_true", dest="as_json")

    p_cat = sub.add_parser("catalog", help="bulk-import canonical OpenNeuro + DANDI datasets from a JSON manifest")
    p_cat.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_cat.add_argument("--manifest", type=Path, required=True, help="JSON file with openneuro[] and dandi[] ID lists")
    p_cat.add_argument("--custody", default="open-public")
    p_cat.add_argument("--workers", type=int, default=12)
    p_cat.add_argument("--json", action="store_true", dest="as_json")

    p_oa = sub.add_parser("openalex", help="import real papers + citation graph from OpenAlex (250M+ works, free API)")
    p_oa.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_oa.add_argument("--query", required=True, help="topic/search query (e.g. 'fMRI foundation model')")
    p_oa.add_argument("--limit", type=int, default=100, help="max papers to import (default: 100)")
    p_oa.add_argument("--sort", default="cited_by_count:desc", help="OpenAlex sort order")
    p_oa.add_argument("--filter", dest="filter_expr", default=None, help="optional OpenAlex filter expression")
    p_oa.add_argument("--json", action="store_true", dest="as_json")

    p_doi = sub.add_parser("doi", help="import one or more papers by DOI via Crossref/OpenAlex")
    p_doi.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_doi.add_argument("dois", nargs="+", help="one or more DOIs (e.g. 10.1038/s41586-020-2649-2)")
    p_doi.add_argument("--json", action="store_true", dest="as_json")

    p_cr = sub.add_parser("crossref", help="import real papers + reference DOIs from free Crossref API")
    p_cr.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_cr.add_argument("--query", required=True, help="topic/search query")
    p_cr.add_argument("--limit", type=int, default=100, help="max papers to import")
    p_cr.add_argument("--json", action="store_true", dest="as_json")

    p_ax = sub.add_parser("arxiv", help="import real open-access preprints from free arXiv Atom API")
    p_ax.add_argument("rokb", type=Path, help="path to Glimmer RO-KB directory")
    p_ax.add_argument("--query", required=True, help="arXiv query (e.g. 'cat:astro-ph.HE AND all:accretion')")
    p_ax.add_argument("--limit", type=int, default=100, help="max preprints to import")
    p_ax.add_argument("--json", action="store_true", dest="as_json")

    args = ap.parse_args(argv)
    if args.source in ("openalex", "doi", "crossref", "arxiv"):
        from glimmer.tools.audit import (
            fetch_arxiv_works,
            fetch_crossref_works,
            fetch_openalex_doi,
            fetch_openalex_works,
            import_openalex_into_rokb,
        )
        if args.source == "openalex":
            works = fetch_openalex_works(args.query, limit=args.limit, sort=args.sort, filter_expr=args.filter_expr)
        elif args.source == "crossref":
            works = fetch_crossref_works(args.query, limit=args.limit)
        elif args.source == "arxiv":
            works = fetch_arxiv_works(args.query, limit=args.limit)
        else:
            works = [fetch_openalex_doi(d) for d in args.dois]
        res = import_openalex_into_rokb(args.rokb, works, sync=True)
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"Imported {res['imported-count']} paper(s) into {res['rokb']} "
                f"({res['internal-cites-edges']} intra-corpus cites edges, {res['retracted-imported']} retracted)."
            )
        return 0 if not res["sync-errors"] else 1
    on_ids: list[str] = []
    da_ids: list[str] = []
    if args.source == "openneuro":
        on_ids = list(args.ids)
        if args.top > 0:
            on_ids = list(dict.fromkeys(on_ids + list_openneuro_dataset_ids(args.top)))
    elif args.source == "dandi":
        da_ids = list(args.ids)
        if args.top > 0:
            da_ids = list(dict.fromkeys(da_ids + list_dandi_dandiset_ids(args.top)))
    elif args.source == "catalog":
        man = json.loads(args.manifest.read_text(encoding="utf-8"))
        on_ids = list(dict.fromkeys(man.get("openneuro") or []))
        da_ids = list(dict.fromkeys(man.get("dandi") or []))

    if not on_ids and not da_ids:
        print("error: specify at least one dataset ID, --top N, or --manifest", file=sys.stderr)
        return 2

    records, failures = fetch_batch(on_ids, da_ids, max_workers=args.workers)
    res = import_records_into_rokb(args.rokb, records, custody_tier=args.custody, sync=True)
    res["failures"] = failures

    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"Glimmer Import ({args.source}): imported {res['imported-count']} dataset(s) "
            f"| failures={len(failures)} | sync={len(res['sync-errors'])} err, {len(res['sync-warnings'])} warn"
        )
        for f in failures[:10]:
            print(f"  ! failed {f['source']}:{f['id']} -> {f['error']}")
    return 1 if res["sync-errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
