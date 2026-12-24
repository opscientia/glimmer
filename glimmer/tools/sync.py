#!/usr/bin/env python3
"""Low-friction RO-KB maintenance: init, sync, status, hash, amend, migrate-references.

Design rules:
  - Zero heavy dependencies (stdlib + PyYAML).
  - Never modifies original source files or `sources/**/SHA256SUMS`.
  - Progressive, non-blocking ergonomics by default; `--check` / `--strict` for CI gates.
  - Emits backwards-compatible enriched `_glimmer-index.json` entries (preserving `{id, type, path}`).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Optional

import yaml

from glimmer.tools.query import extract_status, extract_subtype, extract_summary
from glimmer.tools.validate import (
    iter_sidecar_paths,
    load_schema,
    read_sidecar,
    validate,
)


DEFAULT_WATCH_DIRS = ("writing", "exports", "artifacts", "manuscript", "drafts", "papers")
ARTIFACT_EXTENSIONS = {".pdf", ".docx", ".doc", ".tex", ".md", ".txt", ".csv", ".tsv", ".png", ".svg", ".json", ".bib"}
AMENDMENTS_DIRNAME = "_glimmer-amendments"
COMPATIBLE_INDEX_SCHEMA_RE = re.compile(r"^glimmer/v0\.(?:7|8|9)(?:\.\d+)?$")


def _is_compatible_index_schema(existing_schema: Any, current_schema: str) -> bool:
    if not isinstance(existing_schema, str) or not existing_schema.strip():
        return False
    s = existing_schema.strip()
    return s == current_schema or bool(COMPATIBLE_INDEX_SCHEMA_RE.fullmatch(s))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_body_hash(body: str) -> str:
    """Exact SHA-256 hex digest of a Markdown sidecar's body string."""
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


def _hashes_match(recorded: Any, actual_hex: str) -> bool:
    if not isinstance(recorded, str) or not recorded.strip():
        return False
    rec = recorded.strip()
    if rec.startswith("sha256:"):
        rec = rec[len("sha256:"):]
    return rec == actual_hex


def _write_md_sidecar(path: Path, fm: dict, body: str) -> None:
    dumped = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True)
    path.write_text(f"---\n{dumped}---\n{body}", encoding="utf-8")


def _schema_version() -> str:
    vfile = Path(__file__).parent.parent / "schema" / "glimmer-version"
    return vfile.read_text(encoding="utf-8").strip() if vfile.is_file() else "0.7.0"


def _normalize_edges(edges: Any) -> list[dict]:
    out = []
    for e in (edges or []):
        if isinstance(e, dict) and e.get("type") and e.get("target"):
            out.append({"type": str(e["type"]), "target": str(e["target"])})
    return out


def _iter_target_ids(raw: Any) -> list[str]:
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    if isinstance(raw, list):
        out = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get("node"), str) and item["node"].strip():
                out.append(item["node"].strip())
        return out
    return []


def compile_relational_edges(fm: dict, known_ids: Optional[set[str]] = None) -> list[dict]:
    """Compile top-level relational fields (`based-on`, `method`, `inputs`, `outputs`,
    `produced-by`, `derives-from`, `derived-from`, `experiment`, `superseded-by`) into
    explicit `edges:` entries so authors never hit the dual-syntax orphan trap.

    Existing `edges:` entries (including any extra metadata like `role` or `name`) are
    preserved in order; missing `(type, target)` pairs are appended deterministically.
    """
    raw_edges = [dict(e) for e in (fm.get("edges") or []) if isinstance(e, dict)]
    seen: set[tuple[str, str]] = {
        (str(e["type"]), str(e["target"]))
        for e in raw_edges
        if e.get("type") and e.get("target")
    }
    node_type = str(fm.get("type") or "")
    self_id = str(fm.get("id") or "")

    candidates: list[tuple[str, str]] = []
    if node_type == "finding":
        for tid in _iter_target_ids(fm.get("based-on")):
            candidates.append(("based-on", tid))
        for tid in _iter_target_ids(fm.get("supports")):
            candidates.append(("supports", tid))
        for tid in _iter_target_ids(fm.get("challenged-by")):
            candidates.append(("challenged-by", tid))
        for tid in _iter_target_ids(fm.get("experiment")):
            candidates.append(("supports-experiment", tid))
        for tid in _iter_target_ids(fm.get("superseded-by")):
            candidates.append(("superseded-by", tid))
    elif node_type == "run-record":
        for tid in _iter_target_ids(fm.get("method")):
            candidates.append(("reruns", tid))
        for tid in _iter_target_ids(fm.get("inputs")):
            candidates.append(("consumes", tid))
        for tid in _iter_target_ids(fm.get("outputs")):
            candidates.append(("regenerates", tid))
        for tid in _iter_target_ids(fm.get("experiment")):
            candidates.append(("supports-experiment", tid))
        for tid in _iter_target_ids(fm.get("superseded-by")):
            candidates.append(("superseded-by", tid))
    elif node_type == "derivative":
        for tid in _iter_target_ids(fm.get("produced-by")):
            candidates.append(("produced-by", tid))
        for tid in _iter_target_ids(fm.get("derives-from")) + _iter_target_ids(fm.get("derived-from")):
            candidates.append(("derives-from", tid))
        for tid in _iter_target_ids(fm.get("experiment")):
            candidates.append(("supports-experiment", tid))
        for tid in _iter_target_ids(fm.get("superseded-by")):
            candidates.append(("superseded-by", tid))
    elif node_type == "dataset":
        for tid in _iter_target_ids(fm.get("produced-by")):
            candidates.append(("produced-by", tid))
        for tid in _iter_target_ids(fm.get("derives-from")) + _iter_target_ids(fm.get("derived-from")):
            candidates.append(("derives-from", tid))
    elif node_type in ("concept", "method", "publication", "reference"):
        for tid in _iter_target_ids(fm.get("superseded-by")):
            candidates.append(("superseded-by", tid))

    for etype, target in candidates:
        if not target or target == self_id:
            continue
        if known_ids is not None and target not in known_ids:
            continue
        pair = (etype, target)
        if pair not in seen:
            seen.add(pair)
            raw_edges.append({"type": etype, "target": target})
    return raw_edges


def build_index_entry(rokb: Path, path: Path, fm: dict, body: str, *, known_ids: Optional[set[str]] = None) -> dict:
    """Build one enriched `_glimmer-index.json` node record (superset of {id, type, path})."""
    entry: dict[str, Any] = {
        "id": fm["id"],
        "type": fm["type"],
        "path": path.relative_to(rokb).as_posix(),
        "name": fm.get("name", fm["id"]),
    }
    status = extract_status(fm)
    if status:
        entry["status"] = status
    subtype = extract_subtype(fm)
    if subtype:
        entry["subtype"] = subtype
    if fm.get("claim-kind"):
        entry["claim-kind"] = str(fm["claim-kind"])
    if fm.get("role"):
        entry["role"] = str(fm["role"])
    if fm.get("modified") is not None:
        entry["modified"] = str(fm["modified"])
    if fm.get("provenance-hash"):
        entry["provenance-hash"] = str(fm["provenance-hash"])
    summary = extract_summary(fm, body)
    if summary:
        entry["summary"] = summary
    entry["edges"] = _normalize_edges(compile_relational_edges(fm, known_ids=known_ids))
    return entry


def build_enriched_index(rokb: Path, existing: Optional[dict] = None, *, generated_at: Optional[str] = None) -> dict:
    rokb = Path(rokb)
    existing = existing or {}
    parsed_nodes: list[tuple[Path, dict, str]] = []
    known_ids: set[str] = set()
    program_ids = []
    for path in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(path)
        except ValueError:
            continue
        if not fm.get("id") or not fm.get("type"):
            continue
        parsed_nodes.append((path, fm, body))
        known_ids.add(str(fm["id"]))
        if fm["type"] == "program":
            program_ids.append(fm["id"])

    entries = [
        build_index_entry(rokb, path, fm, body, known_ids=known_ids)
        for path, fm, body in parsed_nodes
    ]

    entries.sort(key=lambda r: (r["path"], r["id"]))
    ver = _schema_version()
    index: dict[str, Any] = {
        "schema": f"glimmer/v{ver}",
        "dataset-name": existing.get("dataset-name") or rokb.resolve().name,
    }
    if existing.get("default-domain"):
        index["default-domain"] = existing["default-domain"]
    if existing.get("description"):
        index["description"] = existing["description"]
    if existing.get("upstream-graph"):
        index["upstream-graph"] = existing["upstream-graph"]
    if existing.get("created"):
        index["created"] = existing["created"]
    root_node = existing.get("root-node") or (program_ids[0] if len(program_ids) == 1 else None)
    if root_node and any(e["id"] == root_node for e in entries):
        index["root-node"] = root_node
    if existing.get("entrypoints"):
        valid_ids = {e["id"] for e in entries}
        kept_eps = [
            ep for ep in existing["entrypoints"]
            if (ep.get("id") if isinstance(ep, dict) else ep) in valid_ids
        ]
        if kept_eps:
            index["entrypoints"] = kept_eps
    index["generated-at"] = generated_at or _utc_now_iso()
    index["node-count"] = len(entries)
    index["nodes"] = entries
    return index


def _project_root_for(rokb: Path) -> Path:
    rokb = Path(rokb).resolve()
    if (rokb / "workspace.json").is_file() or (rokb / ".git").exists():
        return rokb
    if rokb.parent != rokb and (
        (rokb.parent / "workspace.json").is_file()
        or any((rokb.parent / d).is_dir() for d in (*DEFAULT_WATCH_DIRS, "analysis", "inputs", "out"))
        or (rokb.parent / ".git").exists()
        or rokb.name in ("research-program", "rokb")
    ):
        return rokb.parent
    return rokb


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _detect_workspace_drift(
    rokb: Path,
    *,
    watch_dirs: Optional[list[str]] = None,
    workspace_manifest: Optional[Path] = None,
    newest_node_dt: Optional[datetime] = None,
    referenced_paths: Optional[set[str]] = None,
) -> dict:
    project_root = _project_root_for(rokb)
    rokb_resolved = rokb.resolve()
    index_path = rokb_resolved / "_glimmer-index.json"
    baseline_dt = newest_node_dt
    if index_path.is_file():
        idx_dt = datetime.fromtimestamp(index_path.stat().st_mtime, tz=timezone.utc)
        if baseline_dt is None or idx_dt > baseline_dt:
            baseline_dt = idx_dt

    manifest_path = workspace_manifest or (project_root / "workspace.json")
    registered_artifacts: set[str] = set()
    if manifest_path.is_file():
        try:
            ws = json.loads(manifest_path.read_text(encoding="utf-8"))
            for art in ws.get("artifacts") or []:
                if isinstance(art, dict) and art.get("path"):
                    registered_artifacts.add(Path(art["path"]).as_posix())
        except Exception:
            pass

    dirs_to_scan = list(watch_dirs) if watch_dirs else list(DEFAULT_WATCH_DIRS)
    newer_files: list[dict] = []
    unregistered_artifacts: list[str] = []
    max_drift_days = 0.0
    ref_paths = referenced_paths or set()

    for rel_dir in dirs_to_scan:
        d = (project_root / rel_dir).resolve()
        if not d.is_dir():
            continue
        # Skip scanning inside the RO-KB itself
        if d == rokb_resolved or rokb_resolved in d.parents:
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file() or p.name.startswith("."):
                continue
            rel = p.relative_to(project_root).as_posix()
            # Skip built workspace bundles (derived output, not authored drafts)
            parts = Path(rel).parts
            if any(seg in ("workspace", "workspace-checks", "node_modules", "__pycache__") for seg in parts):
                continue
            mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            if baseline_dt is not None and (mtime - baseline_dt).total_seconds() > 3600:
                delta_days = round((mtime - baseline_dt).total_seconds() / 86400.0, 1)
                max_drift_days = max(max_drift_days, delta_days)
                newer_files.append({"path": rel, "modified": mtime.strftime("%Y-%m-%dT%H:%M:%SZ"), "days_newer": delta_days})
            if p.suffix.lower() in ARTIFACT_EXTENSIONS and p.name.lower() != "readme.md":
                if rel not in registered_artifacts and rel not in ref_paths:
                    unregistered_artifacts.append(rel)

    git_dirty: list[str] = []
    try:
        proc = subprocess.run(
            ["git", "-C", str(project_root), "--no-optional-locks", "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            git_dirty = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    except (OSError, subprocess.TimeoutExpired):
        pass

    return {
        "project-root": str(project_root),
        "baseline-timestamp": baseline_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if baseline_dt else None,
        "max-drift-days": max_drift_days,
        "newer-files": newer_files,
        "unregistered-artifacts": unregistered_artifacts,
        "workspace-manifest": str(manifest_path) if manifest_path.is_file() else None,
        "git-dirty": git_dirty[:30],
    }


def status_rokb(
    rokb: Path,
    *,
    watch_dirs: Optional[list[str]] = None,
    workspace_manifest: Optional[Path] = None,
    strict: bool = False,
) -> dict:
    rokb = Path(rokb)
    index_path = rokb / "_glimmer-index.json"
    existing_index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else None

    hash_drift: list[dict] = []
    newest_dt: Optional[datetime] = None
    referenced_paths: set[str] = set()
    on_disk_ids: set[str] = set()

    for path in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(path)
        except ValueError:
            continue
        nid = fm.get("id")
        if nid:
            on_disk_ids.add(nid)
        if path.suffix == ".md":
            actual = compute_body_hash(body)
            recorded = fm.get("provenance-hash")
            if not _hashes_match(recorded, actual):
                hash_drift.append({
                    "id": nid or path.name,
                    "path": path.relative_to(rokb).as_posix(),
                    "recorded": recorded,
                    "actual": actual,
                })
        dt = _parse_iso_dt(fm.get("modified"))
        if dt and (newest_dt is None or dt > newest_dt):
            newest_dt = dt
        for ref in (fm.get("upstream-refs") or []):
            if isinstance(ref, str) and not ref.startswith(("http://", "https://")):
                referenced_paths.add(ref)
        if isinstance(fm.get("output-path"), str):
            referenced_paths.add(fm["output-path"])

    expected_index = build_enriched_index(rokb, existing_index, generated_at="CHECK")
    index_enriched = False
    index_stale = False
    if existing_index and isinstance(existing_index.get("nodes"), list):
        index_enriched = all(isinstance(r, dict) and "name" in r and "edges" in r for r in existing_index["nodes"]) if existing_index["nodes"] else True
        if existing_index.get("nodes") != expected_index["nodes"] or existing_index.get("node-count") != expected_index["node-count"]:
            index_stale = True
    else:
        index_stale = True

    schema = load_schema()
    errors, warnings = validate(rokb, schema, strict=strict)
    drift = _detect_workspace_drift(
        rokb,
        watch_dirs=watch_dirs,
        workspace_manifest=workspace_manifest,
        newest_node_dt=newest_dt,
        referenced_paths=referenced_paths,
    )

    clean = (
        not errors
        and not hash_drift
        and not index_stale
        and not drift["newer-files"]
    )
    return {
        "rokb": str(rokb),
        "node-count": len(on_disk_ids),
        "clean": clean,
        "hash-drift": hash_drift,
        "index": {
            "exists": index_path.is_file(),
            "enriched": index_enriched,
            "stale": index_stale,
        },
        "validation": {
            "error-count": len(errors),
            "warning-count": len(warnings),
            "errors": errors,
            "warnings": warnings,
        },
        "workspace-drift": drift,
    }


def sync_rokb(
    rokb: Path,
    *,
    check: bool = False,
    touch_modified: bool = False,
    build_workspace: bool = False,
    workspace_builder: Optional[Path] = None,
    strict: bool = False,
) -> dict:
    rokb = Path(rokb)
    index_path = rokb / "_glimmer-index.json"
    existing_index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {}

    updated_hashes: list[str] = []
    compiled_edge_files: list[str] = []
    now_iso = _utc_now_iso()

    sidecar_paths = iter_sidecar_paths(rokb)
    known_ids: set[str] = set()
    for path in sidecar_paths:
        try:
            fm, _ = read_sidecar(path)
            if fm.get("id"):
                known_ids.add(str(fm["id"]))
        except ValueError:
            continue

    for path in sidecar_paths:
        try:
            fm, body = read_sidecar(path)
        except ValueError:
            continue
        compiled = compile_relational_edges(fm, known_ids=known_ids)
        edges_added = len(compiled) > len(fm.get("edges") or [])
        if edges_added:
            compiled_edge_files.append(path.relative_to(rokb).as_posix())
            if not check:
                fm["edges"] = compiled

        if path.suffix == ".md":
            actual = compute_body_hash(body)
            hash_changed = not _hashes_match(fm.get("provenance-hash"), actual)
            if hash_changed:
                updated_hashes.append(path.relative_to(rokb).as_posix())
            if (hash_changed or edges_added) and not check:
                fm["provenance-hash"] = actual
                if touch_modified and hash_changed:
                    fm["modified"] = now_iso
                _write_md_sidecar(path, fm, body)
        elif path.suffix == ".json" and edges_added and not check:
            path.write_text(json.dumps(fm, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    new_index = build_enriched_index(rokb, existing_index, generated_at=now_iso)
    old_nodes = existing_index.get("nodes") if isinstance(existing_index, dict) else None
    schema_changed = (
        not _is_compatible_index_schema(existing_index.get("schema"), new_index["schema"])
        if check
        else (existing_index.get("schema") != new_index["schema"])
    )
    index_changed = (
        old_nodes != new_index["nodes"]
        or existing_index.get("node-count") != new_index["node-count"]
        or schema_changed
        or not index_path.is_file()
    )
    if index_changed and not check:
        index_path.write_text(json.dumps(new_index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    schema = load_schema()
    errors, warnings = validate(rokb, schema, strict=strict)

    workspace_built = None
    if build_workspace and not check and not errors:
        project_root = _project_root_for(rokb)
        if workspace_builder:
            cmd = [sys.executable, str(workspace_builder), "--project", str(project_root / "workspace.json"), "--out", str(project_root / "exports/workspace")]
        elif (project_root / "scripts" / "build_workspace.py").is_file():
            cmd = [sys.executable, str(project_root / "scripts" / "build_workspace.py")]
        else:
            cmd = None
        if cmd:
            proc = subprocess.run(cmd, cwd=project_root, capture_output=True, text=True)
            workspace_built = {
                "command": cmd,
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            }
        else:
            workspace_built = {"skipped": "no workspace builder or scripts/build_workspace.py found"}

    return {
        "rokb": str(rokb),
        "mode": "check" if check else "sync",
        "updated-hashes": updated_hashes,
        "compiled-edges": compiled_edge_files,
        "index-changed": index_changed,
        "node-count": new_index["node-count"],
        "errors": errors,
        "warnings": warnings,
        "workspace-build": workspace_built,
    }


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or "project"


def init_rokb(
    target: Path,
    *,
    dataset_name: Optional[str] = None,
    domain: Optional[str] = None,
    with_profile: bool = False,
    with_agents_snippet: bool = False,
    with_ci: bool = False,
) -> dict:
    rokb = Path(target)
    rokb.mkdir(parents=True, exist_ok=True)
    name = dataset_name or rokb.resolve().name
    slug = _slugify(name)
    now = _utc_now_iso()

    for subdir in ("concepts", "methods", "experiments", "datasets", "publications", "references", "standards", AMENDMENTS_DIRNAME):
        (rokb / subdir).mkdir(parents=True, exist_ok=True)

    created_files: list[str] = []
    program_id = f"program-{slug}"
    program_path = rokb / "index.md"
    if not program_path.exists():
        body = (
            f"\n# {name}\n\n"
            f"Research-object knowledge base initialized with Glimmer v{_schema_version()}.\n\n"
            "Add research questions and hypotheses under `concepts/`, external cited works under "
            "`references/`, project drafts under `publications/`, and methods/experiments under "
            "`methods/` and `experiments/`. Run `glimmer sync .` after authoring edits.\n"
        )
        fm: dict[str, Any] = {
            "id": program_id,
            "type": "program",
            "name": name,
            "created": now,
            "modified": now,
            "program-kind": "initiative",
            "status": "active",
            "edges": [],
            "provenance-hash": compute_body_hash(body),
        }
        _write_md_sidecar(program_path, fm, body)
        created_files.append("index.md")

    profile_name = domain or (slug if with_profile else None)
    if with_profile and profile_name:
        prof_dir = rokb / "_glimmer-profiles"
        prof_dir.mkdir(parents=True, exist_ok=True)
        prof_path = prof_dir / f"{profile_name}.yaml"
        if not prof_path.exists():
            prof_doc = {
                "profile": profile_name,
                "standard": f"{name} local research conventions",
                "version": "0.1",
                "status": "local",
                "description": f"Local domain profile for {name}. Add optional or required fields per core node type.",
                "augments": {
                    "concept": {
                        "optional": {
                            "claim-kind": "string",
                            "evidence-status": "string",
                            "design-status": "string",
                        }
                    }
                },
            }
            prof_path.write_text(yaml.safe_dump(prof_doc, sort_keys=False), encoding="utf-8")
            created_files.append(f"_glimmer-profiles/{profile_name}.yaml")

    existing = {
        "dataset-name": name,
        "created": now,
        "root-node": program_id,
    }
    if profile_name:
        existing["default-domain"] = profile_name
    index = build_enriched_index(rokb, existing, generated_at=now)
    (rokb / "_glimmer-index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    created_files.append("_glimmer-index.json")

    agents_path = None
    if with_agents_snippet:
        agents_path = rokb / "AGENTS.glimmer.md"
        agents_path.write_text(
            "# Glimmer RO-KB Protocol\n\n"
            "1. Orient first: `glimmer summary .` (or read `_glimmer-index.json`).\n"
            "2. Query safely (metadata-only by default): `glimmer query . --type concept` and "
            "`glimmer neighbors . <node-id> --hops 1`.\n"
            "3. Search prose: `glimmer search . \"<terms>\"`.\n"
            "4. Put external cited papers under `references/` (`type: reference`) with epistemic edges "
            "(`supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `addresses-concept`).\n"
            "5. Put project outputs under `publications/` (`type: publication`, `role: project-output`).\n"
            "6. Execute reproducible runs with `glimmer run . --experiment <id> -- <command>`.\n"
            "7. After edits, run `glimmer sync .` and `glimmer doctor . --strict`.\n",
            encoding="utf-8",
        )
        created_files.append("AGENTS.glimmer.md")

    if with_ci:
        proj_root = _project_root_for(rokb)
        try:
            rel_rokb = rokb.resolve().relative_to(proj_root).as_posix()
        except ValueError:
            rel_rokb = "."
        if not rel_rokb:
            rel_rokb = "."
        wf_dir = proj_root / ".github" / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)
        wf_path = wf_dir / "glimmer-verify.yml"
        wf_path.write_text(
            "name: Glimmer Provenance & Integrity Gate\n\n"
            "on:\n"
            "  push:\n"
            "  pull_request:\n\n"
            "permissions:\n"
            "  contents: read\n\n"
            "jobs:\n"
            "  verify:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - uses: actions/setup-python@v5\n"
            "        with:\n"
            "          python-version: '3.12'\n"
            "      - name: Install glimmer-rokb\n"
            "        run: python -m pip install glimmer-rokb\n"
            "      - name: Check sync & 9-invariant graph doctor\n"
            f"        run: |\n"
            f"          glimmer sync {rel_rokb} --check\n"
            f"          glimmer doctor {rel_rokb} --strict\n",
            encoding="utf-8",
        )
        created_files.append(wf_path.relative_to(proj_root).as_posix() if proj_root in wf_path.parents else str(wf_path))

        hooks_dir = proj_root / ".githooks"
        hooks_dir.mkdir(parents=True, exist_ok=True)
        hook_path = hooks_dir / "pre-commit"
        hook_path.write_text(
            "#!/usr/bin/env sh\n"
            "set -eu\n"
            f"glimmer sync {rel_rokb} --check\n"
            f"glimmer doctor {rel_rokb}\n",
            encoding="utf-8",
        )
        hook_path.chmod(0o755)
        created_files.append(hook_path.relative_to(proj_root).as_posix() if proj_root in hook_path.parents else str(hook_path))

    errors, warnings = validate(rokb, load_schema())
    return {
        "rokb": str(rokb),
        "dataset-name": name,
        "root-node": program_id,
        "default-domain": profile_name,
        "created-files": created_files,
        "errors": errors,
        "warnings": warnings,
    }


def hash_file(path: Path) -> str:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Not a file: {path}")
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def scaffold_amendment(rokb: Path, method_id: str, reason: str) -> dict:
    rokb = Path(rokb)
    index_path = rokb / "_glimmer-index.json"
    if index_path.is_file():
        idx = json.loads(index_path.read_text(encoding="utf-8"))
        known = {n["id"] for n in idx.get("nodes", []) if isinstance(n, dict) and n.get("id")}
        if method_id not in known:
            raise KeyError(f"Node `{method_id}` not found in {index_path}")
    amend_dir = rokb / AMENDMENTS_DIRNAME
    amend_dir.mkdir(parents=True, exist_ok=True)
    existing_nums = []
    for p in amend_dir.glob("AMEND-*.md"):
        m = re.match(r"AMEND-(\d+)", p.name)
        if m:
            existing_nums.append(int(m.group(1)))
    num = (max(existing_nums) + 1) if existing_nums else 1
    code = f"AMEND-{num:03d}"
    slug = _slugify(method_id)[:40].strip("-")
    out_path = amend_dir / f"{code}-{slug}.md"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_path.write_text(
        f"# {code}: Amendment to [[{method_id}]]\n\n"
        f"- **Date:** {today}\n"
        f"- **Target node:** `[[{method_id}]]`\n"
        f"- **Status:** proposed\n"
        f"- **Reason:** {reason}\n\n"
        "## Checklist before approval\n\n"
        f"1. Update `version` and `modified` in `[[{method_id}]]` (or create a superseding node with `refines` / `superseded-by`).\n"
        "2. Record reviewer / PI approval and effective date.\n"
        "3. Run `glimmer sync <rokb>` and `glimmer status <rokb>` to refresh hashes and index.\n",
        encoding="utf-8",
    )
    return {"code": code, "path": str(out_path), "method": method_id, "reason": reason}


_DEDUP_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "does", "for", "from", "how",
    "in", "into", "is", "it", "of", "on", "or", "study", "test", "that", "the",
    "to", "using", "via", "vs", "with", "whether",
}

_TYPE_SUBDIR = {
    "concept": "concepts",
    "experiment": "experiments",
    "method": "methods",
    "dataset": "datasets",
    "derivative": "derivatives",
    "finding": "findings",
    "publication": "publications",
    "reference": "references",
    "standard": "standards",
    "persona": "personas",
    "organization": "organizations",
    "instrument": "instruments",
    "run-record": "run-records",
}


class DuplicateNodeCandidateError(ValueError):
    """Raised when `glimmer add` detects a likely duplicate canonical node and `--force` was not passed."""

    def __init__(self, message: str, candidates: list[dict]):
        super().__init__(message)
        self.candidates = candidates


def _content_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in _DEDUP_STOPWORDS}


def find_similar_nodes(rokb: Path, node_type: str, title_and_statement: str) -> list[dict]:
    """Query-before-mint deduplication check across existing nodes of `node_type`."""
    query_toks = _content_tokens(title_and_statement)
    if not query_toks:
        return []
    matches: list[dict] = []
    for path in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(path)
        except ValueError:
            continue
        if fm.get("type") != node_type:
            continue
        cand_text = " ".join(
            str(x)
            for x in (fm.get("name"), fm.get("statement"), fm.get("interpretation"), extract_summary(fm, body))
            if x
        )
        cand_toks = _content_tokens(cand_text)
        if not cand_toks:
            continue
        overlap = query_toks & cand_toks
        union = query_toks | cand_toks
        jaccard = len(overlap) / len(union) if union else 0.0
        recall_q = len(overlap) / len(query_toks) if query_toks else 0.0
        if jaccard >= 0.42 or (len(overlap) >= 3 and recall_q >= 0.6):
            matches.append({
                "id": fm.get("id"),
                "name": fm.get("name"),
                "status": extract_status(fm),
                "path": path.relative_to(rokb).as_posix(),
                "score": round(max(jaccard, recall_q), 3),
                "shared-terms": sorted(overlap),
            })
    matches.sort(key=lambda m: (-m["score"], str(m["id"])))
    return matches


def add_node(
    rokb: Path,
    *,
    node_type: str,
    name: str,
    node_id: Optional[str] = None,
    status: Optional[str] = None,
    statement: Optional[str] = None,
    interpretation: Optional[str] = None,
    based_on: Optional[list[str]] = None,
    superseded_by: Optional[str] = None,
    supersedes: Optional[str] = None,
    tool_name: Optional[str] = None,
    version: Optional[str] = None,
    provenance_mode: str = "deterministic",
    concept_kind: str = "hypothesis",
    edges: Optional[list[str]] = None,
    body_text: Optional[str] = None,
    force: bool = False,
) -> dict:
    """Author a canonical RO-KB node with query-before-mint deduplication and strict lifecycle checks."""
    rokb = Path(rokb)
    if node_type not in _TYPE_SUBDIR:
        raise ValueError(f"Unsupported node type `{node_type}`; expected one of {sorted(_TYPE_SUBDIR)}")

    # Lifecycle enforcement before touching disk
    if node_type == "experiment":
        eff_status = status or "planned"
        if eff_status == "superseded":
            raise ValueError(
                "experiment cannot have status `superseded`; update canonical experiment nodes in place, or supersede derivatives instead"
            )
        if eff_status not in ("planned", "active", "executed"):
            raise ValueError(f"experiment status `{eff_status}` invalid; expected one of ['active', 'executed', 'planned']")
    elif node_type == "derivative":
        eff_status = status or "active"
        if eff_status not in ("active", "superseded", "done", "archived"):
            raise ValueError(f"derivative status `{eff_status}` invalid; expected one of ['active', 'archived', 'done', 'superseded']")
        if eff_status == "superseded" and not superseded_by:
            raise ValueError("derivative with status `superseded` requires `--superseded-by <replacement-node-id>`")
    elif node_type == "concept":
        eff_status = status or "open"
    else:
        eff_status = status

    # Index existing IDs and program anchor
    existing_by_id: dict[str, tuple[Path, dict, str]] = {}
    program_id: Optional[str] = None
    for p in iter_sidecar_paths(rokb):
        try:
            fm_p, body_p = read_sidecar(p)
        except ValueError:
            continue
        if fm_p.get("id"):
            existing_by_id[str(fm_p["id"])] = (p, fm_p, body_p)
        if fm_p.get("type") == "program" and program_id is None:
            program_id = str(fm_p.get("id"))

    prefix = "exp" if node_type == "experiment" else ("ref" if node_type == "reference" else ("pub" if node_type == "publication" else node_type))
    resolved_id = node_id or f"{prefix}-{_slugify(name)[:48].strip('-')}"
    if resolved_id in existing_by_id:
        raise ValueError(f"Node ID `{resolved_id}` already exists at {existing_by_id[resolved_id][0].relative_to(rokb).as_posix()}; update it in place")

    if superseded_by and superseded_by not in existing_by_id:
        raise KeyError(f"`--superseded-by` target `{superseded_by}` does not exist in {rokb}")
    if supersedes and supersedes not in existing_by_id:
        raise KeyError(f"`--supersedes` target `{supersedes}` does not exist in {rokb}")

    # Query-before-mint dedup check for experiments & concepts
    if node_type in ("experiment", "concept") and not force:
        probe_text = " ".join(x for x in (name, statement, body_text) if x)
        dups = find_similar_nodes(rokb, node_type, probe_text)
        if dups:
            top = dups[0]
            raise DuplicateNodeCandidateError(
                f"Potential duplicate {node_type} detected: `{top['id']}` ({top['name']}, status={top['status']}, score={top['score']}). "
                f"Reuse/update `{top['id']}` in place, or pass `--force` to mint a distinct node.",
                dups,
            )

    now = _utc_now_iso()
    fm: dict[str, Any] = {
        "id": resolved_id,
        "type": node_type,
        "name": name,
        "created": now,
        "modified": now,
    }
    if eff_status:
        fm["status"] = eff_status

    if node_type == "concept":
        fm["concept-kind"] = concept_kind
        fm["statement"] = statement or name
    elif node_type == "method":
        fm["tool"] = tool_name or "python"
        fm["version"] = version or "1.0"
    elif node_type == "derivative":
        fm["provenance-mode"] = provenance_mode
    elif node_type == "finding":
        if not based_on:
            raise ValueError("finding node requires at least one `--based-on <node-id>` evidence link")
        for bid in based_on:
            if bid not in existing_by_id:
                raise KeyError(f"`--based-on` target `{bid}` does not exist in {rokb}")
        fm["interpretation"] = interpretation or statement or name
        fm["based-on"] = list(based_on)
    elif node_type == "publication":
        fm["pub-status"] = status or "draft"
        fm["role"] = "project-output"

    edge_list: list[dict] = []
    if program_id and resolved_id != program_id:
        edge_list.append({"type": "in-program", "target": program_id})
    for raw_e in (edges or []):
        if ":" not in raw_e:
            raise ValueError(f"Invalid --edge `{raw_e}`; expected `<edge-type>:<target-node-id>`")
        et, tg = raw_e.split(":", 1)
        edge_list.append({"type": et.strip(), "target": tg.strip()})
    if superseded_by:
        fm["superseded-by"] = superseded_by
        edge_list.append({"type": "superseded-by", "target": superseded_by})
    fm["edges"] = compile_relational_edges({**fm, "edges": edge_list})

    body = body_text if body_text is not None else f"\n# {name}\n\n{statement or interpretation or name}\n"
    if not body.startswith("\n"):
        body = "\n" + body
    if not body.endswith("\n"):
        body += "\n"
    fm["provenance-hash"] = compute_body_hash(body)

    out_dir = rokb / _TYPE_SUBDIR[node_type]
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{resolved_id}.md"
    _write_md_sidecar(out_path, fm, body)

    # Optionally mark an older derivative superseded in place pointing to this new node
    if supersedes:
        old_p, old_fm, old_body = existing_by_id[supersedes]
        if old_fm.get("type") == "experiment":
            raise ValueError("Cannot mark an `experiment` superseded; update canonical experiments in place")
        old_fm["status"] = "superseded"
        old_fm["superseded-by"] = resolved_id
        old_fm["modified"] = now
        old_fm["edges"] = compile_relational_edges(old_fm)
        old_fm["provenance-hash"] = compute_body_hash(old_body)
        _write_md_sidecar(old_p, old_fm, old_body)

    sync_res = sync_rokb(rokb, check=False)
    return {
        "id": resolved_id,
        "type": node_type,
        "path": out_path.relative_to(rokb).as_posix(),
        "status": eff_status,
        "superseded-old": supersedes,
        "errors": sync_res["errors"],
        "warnings": sync_res["warnings"],
    }


def migrate_references(rokb: Path, *, mode: str = "role", apply: bool = False) -> dict:
    """Identify external `publication` nodes lacking local `cites-*`/`aggregates` edges and upgrade them.

    mode='role' (default): add `role: external-reference` (keeps `type: publication`, zero breaking changes).
    mode='type': convert `type: publication` -> `type: reference` (removes `role`).
    """
    if mode not in ("role", "type"):
        raise ValueError(f"Invalid mode {mode!r}; expected 'role' or 'type'")
    rokb = Path(rokb)
    candidates = []
    for path in iter_sidecar_paths(rokb):
        if path.suffix != ".md":
            continue
        try:
            fm, body = read_sidecar(path)
        except ValueError:
            continue
        if fm.get("type") != "publication":
            continue
        if fm.get("role") == "project-output":
            continue
        edges = fm.get("edges") or []
        edge_types = {e.get("type") for e in edges if isinstance(e, dict)}
        has_local_cites = any(t.startswith("cites") or t == "aggregates" for t in edge_types)
        if has_local_cites:
            continue
        if mode == "role" and fm.get("role") == "external-reference":
            continue
        candidates.append({"id": fm.get("id"), "path": path.relative_to(rokb).as_posix(), "action": mode})
        if apply:
            if mode == "role":
                fm["role"] = "external-reference"
            else:
                fm["type"] = "reference"
                fm.pop("role", None)
            fm["provenance-hash"] = compute_body_hash(body)
            _write_md_sidecar(path, fm, body)

    sync_res = sync_rokb(rokb, check=False) if (apply and candidates) else None
    return {
        "rokb": str(rokb),
        "mode": mode,
        "applied": apply,
        "count": len(candidates),
        "candidates": candidates,
        "sync": sync_res,
    }


def _print_status_text(st: dict) -> None:
    print(f"Glimmer status: {st['rokb']} ({st['node-count']} nodes)")
    idx = st["index"]
    print(f"  Index:      {'present' if idx['exists'] else 'MISSING'} | enriched={'yes' if idx['enriched'] else 'no'} | {'STALE (run glimmer sync)' if idx['stale'] else 'up to date'}")
    print(f"  Body hash:  {len(st['hash-drift'])} mismatch(es)")
    for h in st["hash-drift"][:10]:
        print(f"    ! {h['path']} ({h['id']})")
    val = st["validation"]
    print(f"  Validation: {val['error-count']} error(s), {val['warning-count']} warning(s)")
    drift = st["workspace-drift"]
    nf = drift["newer-files"]
    ua = drift["unregistered-artifacts"]
    print(f"  Draft/artifact drift (baseline {drift['baseline-timestamp'] or 'unknown'}):")
    if nf:
        print(f"    ! {len(nf)} file(s) newer than graph (max drift: {drift['max-drift-days']} days):")
        for item in nf[:12]:
            print(f"      - {item['path']} (+{item['days_newer']}d, {item['modified']})")
        if len(nf) > 12:
            print(f"      … and {len(nf) - 12} more")
    else:
        print("    ✓ no watched draft/export files newer than graph")
    if ua:
        print(f"    ! {len(ua)} unregistered file(s) in watched draft/export dirs:")
        for p in ua[:12]:
            print(f"      - {p}")
        if len(ua) > 12:
            print(f"      … and {len(ua) - 12} more")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Glimmer RO-KB authoring & maintenance tools.")
    sub = ap.add_subparsers(dest="op", required=True)

    p_sync = sub.add_parser("sync", help="refresh body hashes, rebuild enriched _glimmer-index.json, and validate")
    p_sync.add_argument("rokb", help="path to RO-KB directory")
    p_sync.add_argument("--check", "--dry-run", dest="check", action="store_true", help="check without writing; exit 1 if drift or errors")
    p_sync.add_argument("--touch-modified", action="store_true", help="update `modified` timestamp on sidecars whose body hash changed")
    p_sync.add_argument("--build-workspace", action="store_true", help="rebuild workspace bundle if configured")
    p_sync.add_argument("--workspace-builder", type=Path, default=None, help="explicit path to build_workspace.py")
    p_sync.add_argument("--strict", action="store_true", help="enable strict validator hints")
    p_sync.add_argument("--json", action="store_true", dest="as_json")

    p_st = sub.add_parser("status", help="check hash, index, validation, and project draft/artifact drift")
    p_st.add_argument("rokb", help="path to RO-KB directory")
    p_st.add_argument("--watch-dir", action="append", dest="watch_dirs", help="extra project-relative dir to scan for unindexed drafts/artifacts")
    p_st.add_argument("--workspace", type=Path, default=None, help="explicit path to workspace.json")
    p_st.add_argument("--strict", action="store_true")
    p_st.add_argument("--json", action="store_true", dest="as_json")

    p_init = sub.add_parser("init", help="bootstrap a fresh Glimmer RO-KB")
    p_init.add_argument("rokb", help="target RO-KB directory")
    p_init.add_argument("--name", default=None, help="dataset / project name")
    p_init.add_argument("--domain", default=None, help="default-domain profile name")
    p_init.add_argument("--with-profile", action="store_true", help="scaffold a local domain profile under _glimmer-profiles/")
    p_init.add_argument("--agents-snippet", action="store_true", help="write a starter AGENTS.glimmer.md protocol snippet")
    p_init.add_argument("--ci", action="store_true", dest="with_ci", help="scaffold GitHub Actions workflow + .githooks/pre-commit provenance gate")
    p_init.add_argument("--json", action="store_true", dest="as_json")

    p_add = sub.add_parser("add", help="author a canonical node with query-before-mint deduplication and lifecycle checks")
    p_add.add_argument("rokb", help="path to RO-KB directory")
    p_add.add_argument("--type", required=True, dest="node_type", choices=sorted(_TYPE_SUBDIR), help="node type")
    p_add.add_argument("--name", required=True, help="human-readable title")
    p_add.add_argument("--id", dest="node_id", default=None, help="explicit kebab-case node ID")
    p_add.add_argument("--status", default=None, help="initial lifecycle status")
    p_add.add_argument("--statement", default=None, help="hypothesis/question statement (for concept)")
    p_add.add_argument("--interpretation", default=None, help="grounded claim summary (for finding)")
    p_add.add_argument("--based-on", action="append", dest="based_on", help="evidence node ID (repeatable, required for finding)")
    p_add.add_argument("--superseded-by", default=None, help="replacement node ID (required when derivative status=superseded)")
    p_add.add_argument("--supersedes", default=None, help="mark an older derivative node superseded by this new node")
    p_add.add_argument("--tool", dest="tool_name", default=None, help="tool name (for method)")
    p_add.add_argument("--version", dest="tool_version", default=None, help="tool version (for method)")
    p_add.add_argument("--provenance-mode", choices=["deterministic", "stochastic", "agent-inferred"], default="deterministic")
    p_add.add_argument("--concept-kind", choices=["research-question", "hypothesis", "theme", "construct"], default="hypothesis")
    p_add.add_argument("--edge", action="append", dest="edges", help="outgoing edge `<edge-type>:<target-id>` (repeatable)")
    p_add.add_argument("--body", default=None, help="optional Markdown body text")
    p_add.add_argument("--force", action="store_true", help="bypass query-before-mint duplicate guard")
    p_add.add_argument("--json", action="store_true", dest="as_json")

    p_hash = sub.add_parser("hash", help="print sha256:<hex> for a file")
    p_hash.add_argument("path", help="file to hash")

    p_amend = sub.add_parser("amend", help="scaffold a dated amendment record for an evolving method node")
    p_amend.add_argument("rokb", help="path to RO-KB directory")
    p_amend.add_argument("method_id", help="node id being amended")
    p_amend.add_argument("reason", help="concise rationale for the amendment")

    p_mig = sub.add_parser("migrate-references", help="tag or convert external publication nodes (dry-run by default)")
    p_mig.add_argument("rokb", help="path to RO-KB directory")
    p_mig.add_argument("--mode", choices=["role", "type"], default="role", help="'role' adds role: external-reference; 'type' converts to type: reference")
    p_mig.add_argument("--apply", action="store_true", help="write changes and re-sync index")
    p_mig.add_argument("--json", action="store_true", dest="as_json")

    args = ap.parse_args(argv)
    try:
        if args.op == "sync":
            res = sync_rokb(
                Path(args.rokb),
                check=args.check,
                touch_modified=args.touch_modified,
                build_workspace=args.build_workspace,
                workspace_builder=args.workspace_builder,
                strict=args.strict,
            )
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                verb = "Would update" if args.check else "Updated"
                print(f"Glimmer {res['mode']}: {res['rokb']} ({res['node-count']} nodes)")
                print(f"  {verb} body hashes: {len(res['updated-hashes'])}")
                if res.get("compiled-edges"):
                    print(f"  {verb} relational edges: {len(res['compiled-edges'])} sidecar(s)")
                print(f"  Index {'needs refresh' if args.check and res['index-changed'] else ('updated' if res['index-changed'] else 'unchanged')}")
                print(f"  Validation: {len(res['errors'])} error(s), {len(res['warnings'])} warning(s)")
                for e in res["errors"]:
                    print(f"    ✗ {e}")
                for w in res["warnings"]:
                    print(f"    ! {w}")
                if res["workspace-build"]:
                    print(f"  Workspace build: {res['workspace-build']}")
            if res["errors"]:
                return 1
            if args.check and (res["updated-hashes"] or res.get("compiled-edges") or res["index-changed"]):
                return 1
            if args.strict and res["warnings"]:
                return 2
            return 0

        if args.op == "status":
            st = status_rokb(
                Path(args.rokb),
                watch_dirs=args.watch_dirs,
                workspace_manifest=args.workspace,
                strict=args.strict,
            )
            if args.as_json:
                print(json.dumps(st, indent=2, ensure_ascii=False))
            else:
                _print_status_text(st)
            if st["validation"]["error-count"] > 0:
                return 1
            if args.strict and (
                st["hash-drift"]
                or st["index"]["stale"]
                or st["workspace-drift"]["newer-files"]
                or st["validation"]["warning-count"] > 0
            ):
                return 2
            return 0

        if args.op == "init":
            res = init_rokb(
                Path(args.rokb),
                dataset_name=args.name,
                domain=args.domain,
                with_profile=args.with_profile,
                with_agents_snippet=args.agents_snippet,
                with_ci=args.with_ci,
            )
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"Initialized Glimmer RO-KB at {res['rokb']} (root={res['root-node']})")
                for f in res["created-files"]:
                    print(f"  + {f}")
                print(f"Validation: {len(res['errors'])} error(s), {len(res['warnings'])} warning(s)")
            return 1 if res["errors"] else 0

        if args.op == "add":
            try:
                res = add_node(
                    Path(args.rokb),
                    node_type=args.node_type,
                    name=args.name,
                    node_id=args.node_id,
                    status=args.status,
                    statement=args.statement,
                    interpretation=args.interpretation,
                    based_on=args.based_on,
                    superseded_by=args.superseded_by,
                    supersedes=args.supersedes,
                    tool_name=args.tool_name,
                    version=args.tool_version,
                    provenance_mode=args.provenance_mode,
                    concept_kind=args.concept_kind,
                    edges=args.edges,
                    body_text=args.body,
                    force=args.force,
                )
            except DuplicateNodeCandidateError as dup_exc:
                if args.as_json:
                    print(json.dumps({"error": str(dup_exc), "duplicates": dup_exc.candidates}, indent=2, ensure_ascii=False))
                else:
                    print(f"warning: {dup_exc}", file=sys.stderr)
                    for c in dup_exc.candidates[:5]:
                        print(f"  ~ {c['id']} [{c.get('status') or 'unset'}] {c['name']} (score={c['score']}, shared={','.join(c['shared-terms'][:6])})", file=sys.stderr)
                return 2
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"Added [{res['type']}] {res['id']} -> {res['path']}")
                if res.get("superseded-old"):
                    print(f"  superseded: {res['superseded-old']} -> {res['id']}")
            return 1 if res["errors"] else 0

        if args.op == "hash":
            print(hash_file(Path(args.path)))
            return 0

        if args.op == "amend":
            res = scaffold_amendment(Path(args.rokb), args.method_id, args.reason)
            print(f"Created {res['code']} at {res['path']}")
            return 0

        if args.op == "migrate-references":
            res = migrate_references(Path(args.rokb), mode=args.mode, apply=args.apply)
            if args.as_json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                prefix = "Migrated" if args.apply else "Dry-run: would migrate"
                print(f"{prefix} {res['count']} external publication node(s) using mode={res['mode']}:")
                for c in res["candidates"]:
                    print(f"  - {c['id']} ({c['path']})")
                if not args.apply and res["count"]:
                    print("Re-run with --apply to write changes and re-sync _glimmer-index.json.")
            return 0
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
