#!/usr/bin/env python3
"""Epistemic and cryptographic integrity audit (`glimmer doctor`) and terminology registry (`glimmer terms`).

Promotes the 9 production graph-integrity invariants into the core CLI:
  1. Schema validity & index freshness (0 schema errors, 0 body-hash mismatches, fresh _glimmer-index.json).
  2. Zero broken internal edges in `_glimmer-index.json`.
  3. Zero 0-degree orphan nodes across core research types (when node-count > 1).
  4. Every `finding` has >= 1 indexed `based-on` edge in `_glimmer-index.json`.
  5. Strict lifecycle discipline (canonical `experiment` nodes never `superseded`; `superseded` derivatives name `superseded-by`).
  6. Live SHA-256 verification of `executed` `run-record` scripts, inputs, and outputs on disk (+ unpinned `analysis/**/*.json` coverage in `--strict`).
  7. Participant PII leak guard (`sub-<ID>` regex across RO-KB sidecars and tracked analysis JSONs).
  8. Literature-grounded terminology hygiene (every canonical `concept` cites `literature-sources` or states `coined-term-justification`; zero `deprecated-aliases` in active findings/derivatives/experiments/publications).
  9. Adversarial review promotion gate (any `type: review` with `adjudication: open` and gating status / non-empty `required-controls` blocks `status: supported` promotion on linked findings under `--strict` until resolved by an executed `run-record` or `adjudication: addressed|waived`).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Optional

from glimmer.tools.run import parse_annex_key, _load_project_config
from glimmer.tools.sync import (
    _hashes_match,
    _project_root_for,
    build_enriched_index,
    compute_body_hash,
)
from glimmer.tools.validate import (
    OUT_OF_GRAPH_EDGES,
    iter_sidecar_paths,
    load_schema,
    read_sidecar,
    validate,
)

CORE_RESEARCH_TYPES = {
    "finding",
    "experiment",
    "concept",
    "derivative",
    "dataset",
    "method",
    "instrument",
    "resource",
    "run-record",
    "standard",
    "program",
}

DEFAULT_PII_REGEX = r"\bsub-(?:[0-9]{4,}|[A-Za-z][0-9]{3,})\b"


def _sha256_hex(path: Path) -> str:
    annex = parse_annex_key(path)
    if annex and annex["algorithm"] == "SHA256":
        return annex["digest"]
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _probe_cmd_version(cmd: list[str], timeout: float = 5.0) -> Optional[str]:
    if not shutil.which(cmd[0]):
        return None
    try:
        rc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (rc.stdout or rc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else "available"
    except (OSError, subprocess.SubprocessError):
        return None


def check_environment(project_root: Optional[Path] = None) -> dict[str, Any]:
    """Inspect local execution & storage backend readiness (`git`, `git-annex`, `datalad`, containers)."""
    root = Path(project_root).resolve() if project_root else Path.cwd().resolve()
    git_ver = _probe_cmd_version(["git", "--version"])
    annex_ver = _probe_cmd_version(["git-annex", "version"])
    datalad_ver = _probe_cmd_version(["datalad", "--version"])
    docker_ver = _probe_cmd_version(["docker", "--version"])
    apptainer_ver = _probe_cmd_version(["apptainer", "--version"]) or _probe_cmd_version(["singularity", "--version"])

    datalad_container_ok = False
    if datalad_ver:
        try:
            rc = subprocess.run(
                ["datalad", "containers-list", "--help"],
                capture_output=True, text=True, timeout=5.0,
            )
            datalad_container_ok = rc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            datalad_container_ok = False

    is_git_repo = (root / ".git").exists()
    is_datalad_ds = (root / ".datalad").is_dir()
    git_head: Optional[str] = None
    submodules: dict[str, str] = {}
    if is_git_repo and git_ver:
        try:
            rc = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5.0)
            if rc.returncode == 0:
                git_head = rc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        if (root / ".gitmodules").is_file():
            try:
                rc = subprocess.run(["git", "-C", str(root), "submodule", "status"], capture_output=True, text=True, timeout=5.0)
                if rc.returncode == 0:
                    for line in rc.stdout.splitlines():
                        parts = line.strip().split()
                        if len(parts) >= 2:
                            submodules[parts[1]] = parts[0].lstrip("+-U")
            except (OSError, subprocess.SubprocessError):
                pass

    datalad_ready = bool(datalad_ver and annex_ver)
    tier = "tier-2-datalad-backed" if (datalad_ready and is_datalad_ds) else (
        "tier-2-datalad-available" if datalad_ready else "tier-1-glimmer-native"
    )
    remediation: list[str] = []
    if not annex_ver:
        remediation.append("Install git-annex (`brew install git-annex` on macOS or `apt install git-annex` on Debian/Ubuntu).")
    if not datalad_ver:
        remediation.append("Install DataLad + container extension (`pip install 'glimmer-rokb[datalad]'`).")
    elif not datalad_container_ok:
        remediation.append("Install datalad-container for containerized replay (`pip install datalad-container`).")
    if datalad_ready and not is_datalad_ds:
        remediation.append(f"Initialize DataLad in `{root}` (`datalad create --force`) to enable native `datalad run` commits.")

    return {
        "project-root": str(root),
        "tier": tier,
        "datalad-ready": datalad_ready,
        "is-git-repo": is_git_repo,
        "is-datalad-dataset": is_datalad_ds,
        "git-head": git_head,
        "submodules": submodules,
        "tools": {
            "git": git_ver,
            "git-annex": annex_ver,
            "datalad": datalad_ver,
            "datalad-container": datalad_container_ok,
            "docker": docker_ver,
            "apptainer": apptainer_ver,
        },
        "remediation": remediation,
    }


def _clean_hex(val: Any) -> str:
    s = str(val or "").strip().lower()
    if s.startswith("sha256:"):
        s = s[len("sha256:"):]
    return s


TERMINOLOGY_SCAN_TYPES = {"finding", "derivative", "experiment", "publication"}


def _str_list(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def collect_terms(rokb: Path) -> list[dict[str, Any]]:
    """Return sorted canonical terminology entries declared on `concept` nodes in `rokb`."""
    rokb = Path(rokb).resolve()
    entries: list[dict[str, Any]] = []
    for p in iter_sidecar_paths(rokb):
        try:
            fm, _ = read_sidecar(p)
        except ValueError:
            continue
        if fm.get("type") != "concept":
            continue
        canonical = str(fm.get("canonical-term") or "").strip()
        aliases = _str_list(fm.get("deprecated-aliases"))
        lit_sources = _str_list(fm.get("literature-sources"))
        coined_just = str(fm.get("coined-term-justification") or "").strip()
        units = str(fm.get("units") or "").strip()
        if not canonical and not aliases and not lit_sources and not coined_just:
            continue
        cite_edges = [
            str(e.get("target"))
            for e in (fm.get("edges") or [])
            if isinstance(e, dict) and e.get("type") in ("cites", "extends") and e.get("target")
        ]
        grounding = (
            "literature"
            if (lit_sources or cite_edges)
            else ("coined-justified" if coined_just else "ungrounded")
        )
        entries.append({
            "id": str(fm.get("id") or p.stem),
            "name": str(fm.get("name") or ""),
            "canonical-term": canonical or str(fm.get("name") or ""),
            "units": units,
            "grounding": grounding,
            "literature-sources": lit_sources,
            "cites-edges": cite_edges,
            "coined-term-justification": coined_just,
            "deprecated-aliases": aliases,
            "path": p.relative_to(rokb).as_posix(),
        })
    entries.sort(key=lambda x: x["id"])
    return entries


def _audit_terminology(rokb: Path, sidecars: dict[str, tuple[Path, dict, str]]) -> dict[str, Any]:
    """Enforce Invariant #8: literature-grounded terminology & deprecated-alias firewall."""
    violations: list[str] = []
    canonical_count = 0
    lit_grounded = 0
    coined_grounded = 0
    ungrounded = 0
    alias_rules: list[tuple[str, re.Pattern[str], str, str]] = []

    for nid, (p, fm, _) in sorted(sidecars.items()):
        if fm.get("type") != "concept":
            continue
        canonical = str(fm.get("canonical-term") or "").strip()
        lit_sources = _str_list(fm.get("literature-sources"))
        coined_just = str(fm.get("coined-term-justification") or "").strip()
        aliases = _str_list(fm.get("deprecated-aliases"))
        cite_edges = [
            e for e in (fm.get("edges") or [])
            if isinstance(e, dict) and e.get("type") in ("cites", "extends") and e.get("target")
        ]

        if canonical:
            canonical_count += 1
            if lit_sources or cite_edges:
                lit_grounded += 1
            elif coined_just:
                coined_grounded += 1
            else:
                ungrounded += 1
                violations.append(
                    f"[UNGROUNDED TERM] {nid} declares canonical-term `{canonical}` without "
                    f"`literature-sources` (or `cites` edge) or `coined-term-justification`"
                )

        target_term = canonical or str(fm.get("name") or nid)
        for alias in aliases:
            pat = re.compile(r"\b" + re.escape(alias) + r"\b", re.IGNORECASE)
            alias_rules.append((alias, pat, target_term, nid))

    alias_hits = 0
    if alias_rules:
        for nid, (p, fm, body) in sorted(sidecars.items()):
            ntype = str(fm.get("type") or "")
            status = str(fm.get("status") or "").lower()
            if ntype not in TERMINOLOGY_SCAN_TYPES or status in ("superseded", "archived"):
                continue
            searchable = "\n".join([
                str(fm.get("name") or ""),
                str(fm.get("summary") or ""),
                body or "",
            ])
            rel_p = p.relative_to(rokb).as_posix()
            for alias, pat, target_term, concept_id in alias_rules:
                if pat.search(searchable):
                    alias_hits += 1
                    violations.append(
                        f"[DEPRECATED ALIAS] {rel_p} ({nid}) uses deprecated term `{alias}` — "
                        f"use canonical term `{target_term}` (defined in {concept_id})"
                    )

    total_checks = max(1, canonical_count + len(alias_rules))
    hygiene_score = round(max(0.0, 100.0 * (1.0 - len(violations) / total_checks)), 1) if violations else 100.0
    return {
        "violations": violations,
        "summary": {
            "canonical-concepts": canonical_count,
            "literature-grounded": lit_grounded,
            "coined-justified": coined_grounded,
            "ungrounded": ungrounded,
            "deprecated-aliases-tracked": len(alias_rules),
            "deprecated-alias-hits": alias_hits,
            "hygiene-score": hygiene_score,
        },
    }


def main_terms(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer terms",
        description="List canonical literature-grounded terms, units, and deprecated aliases in a Glimmer RO-KB.",
    )
    ap.add_argument("rokb", help="path to a Glimmer RO-KB directory")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    entries = collect_terms(Path(args.rokb))
    if args.as_json:
        print(json.dumps({"rokb": str(Path(args.rokb).resolve()), "count": len(entries), "terms": entries}, indent=2, ensure_ascii=False))
        return 0

    if not entries:
        print(f"No canonical terminology concepts declared in {args.rokb}.")
        print("Tip: add `canonical-term:`, `units:`, `literature-sources:`, and `deprecated-aliases:` to `type: concept` sidecars.")
        return 0

    print(f"Glimmer Terminology Registry ({len(entries)} canonical concept(s)):")
    for e in entries:
        units_str = f" [{e['units']}]" if e["units"] else ""
        src_count = len(e["literature-sources"]) + len(e["cites-edges"])
        g_badge = f"literature ({src_count} ref)" if e["grounding"] == "literature" else e["grounding"]
        print(f"  • {e['canonical-term']}{units_str}  ({e['id']} | {g_badge})")
        if e["literature-sources"]:
            print(f"      sources: {', '.join(e['literature-sources'][:3])}")
        elif e["coined-term-justification"]:
            print(f"      coined-justification: {e['coined-term-justification']}")
        if e["deprecated-aliases"]:
            print(f"      deprecated-aliases: {', '.join(e['deprecated-aliases'])}")
    return 0


def _run_coverage(sidecars: dict[str, tuple[Path, dict, str]]) -> dict[str, Any]:
    """List derivatives that no executed run-record names as an output (advice, not an invariant)."""
    derivatives = {nid for nid, (_, fm, _) in sidecars.items() if fm.get("type") == "derivative"}
    covered = {
        pin.get("node")
        for _, fm, _ in sidecars.values()
        if fm.get("type") == "run-record" and str(fm.get("status") or "").lower() in ("executed", "verified")
        for pin in (fm.get("outputs") if isinstance(fm.get("outputs"), list) else [])
        if isinstance(pin, dict)
    }
    return {"derivatives": len(derivatives), "without-run-record": sorted(derivatives - covered)}


def _audit_adversarial_reviews(
    sidecars: dict[str, tuple[Path, dict, str]],
    *,
    strict: bool,
) -> dict[str, Any]:
    """Enforce Invariant #9: 2-tier open-submission / evidence-gated adversarial review promotion gate."""
    violations: list[str] = []
    advisories: list[str] = []
    total_reviews = 0
    open_gating = 0
    addressed = 0
    waived = 0
    falsifications_logged = 0

    # Collect executed run-records that explicitly resolve a review node via `resolves-review` edge
    # and carry a passing replay-verdict (never a failed/mismatched run falsely marked status=executed).
    from glimmer.tools.run import SUCCESS as _RUN_SUCCESS

    resolved_by_run: set[str] = set()
    for _, (_, fm, _) in sidecars.items():
        if fm.get("type") == "run-record" and str(fm.get("status") or "").lower() == "executed":
            rv = fm.get("replay-verdict")
            if isinstance(rv, dict):
                rv_verdict = str(rv.get("verdict") or "").strip().lower()
                rv_exit = rv.get("exit-code")
                if rv_verdict and rv_verdict not in _RUN_SUCCESS:
                    continue
                if isinstance(rv_exit, int) and rv_exit != 0:
                    continue
            for e in (fm.get("edges") or []):
                if isinstance(e, dict) and e.get("type") == "resolves-review" and e.get("target"):
                    resolved_by_run.add(str(e["target"]))

    for rid, (_, fm, _) in sorted(sidecars.items()):
        if fm.get("type") != "review":
            continue
        total_reviews += 1
        adj = str(fm.get("adjudication") or "open").lower()
        mode = str(fm.get("review-mode") or "").lower()
        req_controls = _str_list(fm.get("required-controls"))
        gating_flag = fm.get("gating")
        is_gating = (
            bool(gating_flag)
            if gating_flag is not None
            else (bool(req_controls) or mode == "blind")
        )
        outcome = str(fm.get("impact-outcome") or "").lower()
        if outcome in ("falsified-claim", "caught-integrity-bug"):
            falsifications_logged += 1

        if adj == "addressed":
            addressed += 1
            continue
        if adj == "waived":
            waived += 1
            continue

        if adj == "open" and is_gating:
            open_gating += 1
            if rid in resolved_by_run:
                continue
            # Inspect challenged / control-gated target findings
            targets = [
                str(e.get("target"))
                for e in (fm.get("edges") or [])
                if isinstance(e, dict)
                and e.get("type") in ("challenges", "requires-control")
                and e.get("target")
            ]
            for tid in targets:
                if tid not in sidecars:
                    continue
                _, tfm, _ = sidecars[tid]
                if tfm.get("type") == "finding" and str(tfm.get("status") or "").lower() == "supported":
                    msg = (
                        f"[UNRESOLVED REVIEW CHALLENGE] finding `{tid}` has status=`supported` while gating "
                        f"review `{rid}` (mode={mode}, controls={len(req_controls)}) remains adjudication=`open`"
                    )
                    if strict:
                        violations.append(msg)
                    else:
                        advisories.append(msg)

    return {
        "violations": violations,
        "advisories": advisories,
        "summary": {
            "total": total_reviews,
            "open-gating": open_gating,
            "addressed": addressed,
            "waived": waived,
            "falsifications-logged": falsifications_logged,
        },
    }


def run_doctor(
    rokb: Path,
    *,
    strict: bool = False,
    project_root: Optional[Path] = None,
    pii_regex: Optional[str] = DEFAULT_PII_REGEX,
    check_analysis_coverage: Optional[bool] = None,
    require_datalad: bool = False,
    include_env: bool = False,
) -> dict[str, Any]:
    rokb = Path(rokb).resolve()
    proj_root = Path(project_root).resolve() if project_root else _project_root_for(rokb)
    proj_cfg = _load_project_config(proj_root, rokb)
    enforce_datalad = bool(require_datalad or proj_cfg.get("require-datalad") or proj_cfg.get("require_datalad"))
    env_report = check_environment(proj_root) if (include_env or enforce_datalad) else None
    index_path = rokb / "_glimmer-index.json"

    violations: list[str] = []
    advisories: list[str] = []
    invariant_status: dict[str, bool] = {
        "1-schema-and-index-sync": True,
        "2-zero-broken-edges": True,
        "3-zero-orphans": True,
        "4-grounded-findings": True,
        "5-lifecycle-discipline": True,
        "6-live-sha256-and-coverage": True,
        "7-pii-firewall": True,
        "8-terminology-grounding": True,
        "9-adversarial-review-gate": True,
    }

    if not index_path.is_file():
        violations.append(f"[INDEX MISSING] {index_path} does not exist (run `glimmer sync`)")
        for k in invariant_status:
            invariant_status[k] = False
        return {
            "rokb": str(rokb),
            "project-root": str(proj_root),
            "passed": False,
            "invariants-passed": 0,
            "invariants-total": len(invariant_status),
            "invariants": invariant_status,
            "node-count": 0,
            "edge-count": 0,
            "sha256-verified": 0,
            "violations": violations,
            "advisories": advisories,
        }

    schema = load_schema()
    val_errors, val_warnings = validate(rokb, schema, strict=strict)
    for err in val_errors:
        violations.append(f"[SCHEMA] {err}")
        invariant_status["1-schema-and-index-sync"] = False
    for warn in val_warnings:
        if strict:
            violations.append(f"[STRICT WARNING] {warn}")
            invariant_status["1-schema-and-index-sync"] = False
        else:
            advisories.append(warn)

    existing_index = json.loads(index_path.read_text(encoding="utf-8"))
    expected_index = build_enriched_index(rokb, existing_index, generated_at="CHECK")
    if (
        existing_index.get("nodes") != expected_index["nodes"]
        or existing_index.get("node-count") != expected_index["node-count"]
    ):
        violations.append("[STALE INDEX] _glimmer-index.json is out of sync with sidecars on disk (run `glimmer sync`)")
        invariant_status["1-schema-and-index-sync"] = False

    sidecars: dict[str, tuple[Path, dict, str]] = {}
    for p in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(p)
        except ValueError as exc:
            violations.append(f"[PARSE] {exc}")
            invariant_status["1-schema-and-index-sync"] = False
            continue
        nid = fm.get("id")
        if nid:
            sidecars[str(nid)] = (p, fm, body)
        if p.suffix == ".md":
            actual_body_h = compute_body_hash(body)
            if not _hashes_match(fm.get("provenance-hash"), actual_body_h):
                violations.append(f"[BODY HASH DRIFT] {p.relative_to(rokb).as_posix()} ({nid}) provenance-hash is stale")
                invariant_status["1-schema-and-index-sync"] = False

    nodes = existing_index.get("nodes") or []
    id_map = {n["id"]: n for n in nodes if isinstance(n, dict) and n.get("id")}

    # Invariant 2: Zero broken internal edges
    out_deg: dict[str, int] = defaultdict(int)
    in_deg: dict[str, int] = defaultdict(int)
    finding_based_on: dict[str, int] = defaultdict(int)
    total_edges = 0

    for n in nodes:
        if not isinstance(n, dict) or not n.get("id"):
            continue
        u = n["id"]
        for e in (n.get("edges") or []):
            if not isinstance(e, dict):
                continue
            v = str(e.get("target") or "")
            et = str(e.get("type") or "")
            if not v or not et:
                continue
            total_edges += 1
            out_deg[u] += 1
            if v in id_map:
                in_deg[v] += 1
            elif et not in OUT_OF_GRAPH_EDGES and ":" not in v:
                violations.append(f"[BROKEN EDGE] {u} --({et})--> {v} (target does not exist in index)")
                invariant_status["2-zero-broken-edges"] = False
            if n.get("type") == "finding" and et == "based-on" and v in id_map:
                finding_based_on[u] += 1

    # Invariant 3: Zero 0-degree orphans across core research types (when graph has > 1 node)
    if len(nodes) > 1:
        for n in nodes:
            if not isinstance(n, dict) or not n.get("id"):
                continue
            nid = n["id"]
            ntype = str(n.get("type") or "")
            if ntype in CORE_RESEARCH_TYPES and (out_deg[nid] + in_deg[nid]) == 0:
                violations.append(f"[ORPHAN 0-DEGREE] [{ntype}] {nid} has 0 inbound and 0 outbound indexed edges")
                invariant_status["3-zero-orphans"] = False

    # Invariant 4: Grounded findings
    for n in nodes:
        if isinstance(n, dict) and n.get("type") == "finding":
            nid = n["id"]
            if finding_based_on[nid] == 0:
                violations.append(f"[UNGROUNDED FINDING] {nid} has no indexed `based-on` edge in _glimmer-index.json")
                invariant_status["4-grounded-findings"] = False

    # Invariant 5: Lifecycle discipline
    for nid, (p, fm, _) in sorted(sidecars.items()):
        ntype = fm.get("type")
        st = fm.get("status")
        if ntype == "experiment":
            if st == "superseded":
                violations.append(f"[SUPERSEDED EXPERIMENT] {nid}: update canonical experiments in place; only derivatives may be `superseded`")
                invariant_status["5-lifecycle-discipline"] = False
            elif strict and not st and not fm.get("design-status"):
                violations.append(f"[MISSING STATUS] experiment {nid} has no `status`")
                invariant_status["5-lifecycle-discipline"] = False
        elif ntype == "derivative" and st == "superseded":
            sup_edges = [
                e.get("target")
                for e in (fm.get("edges") or [])
                if isinstance(e, dict) and e.get("type") == "superseded-by" and e.get("target") in id_map
            ]
            sup_field = fm.get("superseded-by")
            if not sup_edges and not (isinstance(sup_field, str) and sup_field in id_map):
                violations.append(f"[UNLINKED SUPERSEDED DERIVATIVE] {nid} has status=superseded without a valid `superseded-by` target")
                invariant_status["5-lifecycle-discipline"] = False

    # Invariant 6: Live SHA-256 verification of executed run-records & analysis JSON coverage
    pinned_outputs: set[str] = set()
    sha_checked = 0
    executed_runs = 0
    for nid, (p, fm, _) in sorted(sidecars.items()):
        if fm.get("type") != "run-record" or fm.get("status") != "executed":
            continue
        executed_runs += 1
        cmd = str(fm.get("command") or "")
        wf_sha = _clean_hex(fm.get("workflow-definition-sha"))
        if wf_sha and len(wf_sha) == 64:
            script_candidates: list[Path] = []
            if isinstance(fm.get("workflow-script"), str) and fm["workflow-script"].strip():
                ws = fm["workflow-script"].strip()
                if not ws.startswith("~"):
                    script_candidates.append(proj_root / ws)
            try:
                toks = shlex.split(cmd)
            except ValueError:
                toks = cmd.split()
            for tok in toks:
                if tok.endswith((".py", ".R", ".sh")) and not Path(tok).is_absolute():
                    script_candidates.append(proj_root / tok)
            for cand in script_candidates:
                if cand.is_file():
                    act = _sha256_hex(cand)
                    sha_checked += 1
                    if act != wf_sha:
                        violations.append(
                            f"[SCRIPT SHA DRIFT] {nid}: {cand.relative_to(proj_root).as_posix()} expected={wf_sha[:12]} actual={act[:12]}"
                        )
                        invariant_status["6-live-sha256-and-coverage"] = False
                    break

        for inp in (fm.get("inputs") or []):
            if not isinstance(inp, dict):
                continue
            in_sha = _clean_hex(inp.get("sha256"))
            in_rel = inp.get("path")
            if in_sha and len(in_sha) == 64 and isinstance(in_rel, str) and in_rel.strip():
                in_fp = (proj_root / in_rel) if not Path(in_rel).is_absolute() else Path(in_rel)
                annex = parse_annex_key(in_fp)
                if annex and annex["algorithm"] == "SHA256":
                    sha_checked += 1
                    if annex["digest"] != in_sha:
                        violations.append(
                            f"[INPUT ANNEX SHA DRIFT] {nid}: {in_rel} expected={in_sha[:12]} actual={annex['digest'][:12]}"
                        )
                        invariant_status["6-live-sha256-and-coverage"] = False
                elif in_fp.is_file():
                    act = _sha256_hex(in_fp)
                    sha_checked += 1
                    if act != in_sha:
                        violations.append(
                            f"[INPUT SHA DRIFT] {nid}: {in_rel} expected={in_sha[:12]} actual={act[:12]}"
                        )
                        invariant_status["6-live-sha256-and-coverage"] = False

        for out_pin in (fm.get("outputs") or []):
            if not isinstance(out_pin, dict):
                continue
            op = str(out_pin.get("output-path") or "").strip()
            eh = _clean_hex(out_pin.get("expected-hash"))
            tier = str(out_pin.get("tier") or "")
            if not op:
                violations.append(f"[UNPINNED RUN OUTPUT] {nid} has an output entry missing `output-path`")
                invariant_status["6-live-sha256-and-coverage"] = False
                continue
            pinned_outputs.add(Path(op).as_posix())
            fp = (proj_root / op) if not Path(op).is_absolute() else Path(op)
            if fp.is_symlink() and not fp.exists():
                annex = parse_annex_key(fp)
                if annex and annex["algorithm"] == "SHA256" and eh and len(eh) == 64 and tier != "normalized-content":
                    sha_checked += 1
                    if annex["digest"] != eh:
                        violations.append(
                            f"[OUTPUT ANNEX SHA DRIFT] {nid}: {op} expected={eh[:12]} actual={annex['digest'][:12]}"
                        )
                        invariant_status["6-live-sha256-and-coverage"] = False
                else:
                    advisories.append(f"{nid}: annex-offloaded output `{op}` not materialized locally")
                continue
            if not fp.is_file():
                if strict:
                    violations.append(f"[MISSING OUTPUT FILE] {nid}: `{op}` does not exist under {proj_root}")
                    invariant_status["6-live-sha256-and-coverage"] = False
                else:
                    advisories.append(f"{nid}: declared output `{op}` not present on local disk")
                continue
            if eh and len(eh) == 64:
                if tier == "normalized-content":
                    from glimmer.tools.run import normalized_hash
                    norm_h, _ = normalized_hash(fp)
                    act = _clean_hex(norm_h)
                else:
                    act = _sha256_hex(fp)
                sha_checked += 1
                if act != eh:
                    violations.append(
                        f"[OUTPUT SHA DRIFT] {nid}: {op} expected={eh[:12]} actual={act[:12]}"
                    )
                    invariant_status["6-live-sha256-and-coverage"] = False

    enforce_coverage = check_analysis_coverage if check_analysis_coverage is not None else (strict and executed_runs > 0)
    analysis_dir = proj_root / "analysis"
    if analysis_dir.is_dir() and analysis_dir.resolve() != rokb:
        for jf in sorted(analysis_dir.rglob("*.json")):
            if any(part.startswith(".") for part in jf.relative_to(proj_root).parts):
                continue
            rel = jf.relative_to(proj_root).as_posix()
            if rel not in pinned_outputs:
                if enforce_coverage:
                    violations.append(f"[UNPINNED ANALYSIS JSON] {rel} is not pinned in any `run-record` outputs[]")
                    invariant_status["6-live-sha256-and-coverage"] = False
                else:
                    advisories.append(f"unpinned analysis artifact: {rel}")

    # Invariant 7: Participant PII firewall
    if pii_regex:
        pii_pat = re.compile(pii_regex)
        scan_targets: list[Path] = list(iter_sidecar_paths(rokb))
        if analysis_dir.is_dir() and analysis_dir.resolve() != rokb:
            scan_targets.extend(sorted(analysis_dir.rglob("*.json")))
        for p in scan_targets:
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            m = pii_pat.search(txt)
            if m:
                try:
                    rel_p = p.relative_to(proj_root).as_posix()
                except ValueError:
                    rel_p = str(p)
                violations.append(f"[PII LEAK] {rel_p} contains raw participant identifier `{m.group(0)}`")
                invariant_status["7-pii-firewall"] = False

    if enforce_datalad and env_report is not None:
        if not env_report["datalad-ready"]:
            violations.append(
                "[DATALAD BACKEND UNAVAILABLE] require-datalad is enabled, but `datalad` and/or `git-annex` are missing. "
                + " ".join(env_report["remediation"])
            )
            invariant_status["6-live-sha256-and-coverage"] = False
        elif not env_report["is-datalad-dataset"]:
            violations.append(
                f"[NOT A DATALAD DATASET] require-datalad is enabled, but `{proj_root}` has no `.datalad/` directory."
            )
            invariant_status["6-live-sha256-and-coverage"] = False

    # Invariant 8: Literature-grounded terminology hygiene
    term_report = _audit_terminology(rokb, sidecars)
    for tv in term_report["violations"]:
        violations.append(tv)
        invariant_status["8-terminology-grounding"] = False

    # Invariant 9: Adversarial review promotion gate
    review_report = _audit_adversarial_reviews(sidecars, strict=strict)
    for rv in review_report["violations"]:
        violations.append(rv)
        invariant_status["9-adversarial-review-gate"] = False
    advisories.extend(review_report["advisories"])

    passed_count = sum(1 for ok in invariant_status.values() if ok)
    out_dict: dict[str, Any] = {
        "rokb": str(rokb),
        "project-root": str(proj_root),
        "passed": len(violations) == 0,
        "invariants-passed": passed_count,
        "invariants-total": len(invariant_status),
        "invariants": invariant_status,
        "node-count": len(nodes),
        "edge-count": total_edges,
        "sha256-verified": sha_checked,
        "pinned-outputs": len(pinned_outputs),
        "terminology": term_report["summary"],
        "reviews": review_report["summary"],
        "run-coverage": _run_coverage(sidecars),
        "violations": violations,
        "advisories": advisories,
    }
    if env_report is not None:
        out_dict["environment"] = env_report
    return out_dict


def _print_env_report(env: dict[str, Any]) -> None:
    tools = env["tools"]
    print(f"Glimmer Environment ({env['tier']}): {env['project-root']}")
    print(f"  git:               {tools['git'] or 'MISSING'}")
    print(f"  git-annex:         {tools['git-annex'] or 'MISSING'}")
    print(f"  datalad:           {tools['datalad'] or 'MISSING'}")
    print(f"  datalad-container: {'available' if tools['datalad-container'] else 'MISSING'}")
    print(f"  containers:        docker={tools['docker'] or 'none'} | apptainer={tools['apptainer'] or 'none'}")
    print(f"  dataset:           git={env['is-git-repo']} | datalad={env['is-datalad-dataset']} | head={(env['git-head'] or 'none')[:12]}")
    if env["submodules"]:
        print(f"  submodules:        {len(env['submodules'])} tracked ({', '.join(sorted(env['submodules'])[:5])})")
    if env["remediation"]:
        print("  Remediation:")
        for r in env["remediation"]:
            print(f"    -> {r}")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="glimmer doctor",
        description="Run the 9-invariant epistemic/terminology/review-gate/cryptographic integrity audit and optional DataLad environment preflight.",
    )
    ap.add_argument("rokb", nargs="?", default=None, help="path to a Glimmer RO-KB directory (optional with --env)")
    ap.add_argument("--env", action="store_true", help="inspect git, git-annex, DataLad, and container backend readiness")
    ap.add_argument("--require-datalad", action="store_true", help="fail closed if DataLad/git-annex or `.datalad/` are unavailable")
    ap.add_argument("--strict", action="store_true", help="treat warnings, missing local outputs, and unpinned analysis JSONs as hard errors")
    ap.add_argument("--project-root", type=Path, default=None, help="explicit project/repo root directory")
    ap.add_argument("--pii-regex", default=DEFAULT_PII_REGEX, help="regex for raw participant PII detection (pass '' to disable)")
    ap.add_argument("--check-analysis-coverage", action="store_true", default=None, help="require 100%% of analysis/**/*.json to be pinned by an executed run-record")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    if args.rokb is None:
        if not args.env:
            ap.error("the following arguments are required: rokb (or pass --env for standalone backend check)")
        env = check_environment(args.project_root)
        ok = True
        if args.require_datalad and not (env["datalad-ready"] and env["is-datalad-dataset"]):
            ok = False
        if args.as_json:
            print(json.dumps({**env, "passed": ok}, indent=2, ensure_ascii=False))
        else:
            _print_env_report(env)
            if not ok:
                print("FAILED: --require-datalad gate not satisfied.")
        return 0 if ok else 1

    res = run_doctor(
        Path(args.rokb),
        strict=args.strict,
        project_root=args.project_root,
        pii_regex=args.pii_regex or None,
        check_analysis_coverage=args.check_analysis_coverage,
        require_datalad=args.require_datalad,
        include_env=args.env,
    )

    if args.as_json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("environment"):
            _print_env_report(res["environment"])
        print(
            f"Glimmer Doctor: {res['node-count']} nodes | {res['edge-count']} edges | "
            f"{res['sha256-verified']} SHA-256 pins verified | "
            f"{res['invariants-passed']}/{res['invariants-total']} invariants passed"
        )
        coverage = res.get("run-coverage") or {}
        if missing := coverage.get("without-run-record"):
            print(f"{len(missing)} of {coverage['derivatives']} results have no run-record, so `glimmer rerun` cannot check them:")
            for nid in missing[:10]:
                print(f"  - {nid}")
            if len(missing) > 10:
                print(f"  ... and {len(missing) - 10} more (see --json)")
        if res["violations"]:
            print(f"FAILED with {len(res['violations'])} violation(s):")
            for v in res["violations"]:
                print(f"  ✗ {v}")
        else:
            print(f"PASSED: {res['invariants-passed']}/{res['invariants-total']} epistemic and cryptographic invariants satisfied (0 violations).")
        if res["advisories"]:
            print(f"Advisories ({len(res['advisories'])}):")
            for a in res["advisories"][:15]:
                print(f"  ! {a}")
            if len(res["advisories"]) > 15:
                print(f"  ... and {len(res['advisories']) - 15} more")

    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
