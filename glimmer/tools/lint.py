#!/usr/bin/env python3
"""Written-artifact freshness & cohesion linter, human verifier, and co-dependency impact analyzer.

Implements RFC-009 for `glimmer-rokb` v0.9.0:
  - `glimmer lint <rokb> [node-id] [--strict] [--json]`
  - `glimmer verify <rokb> <node-id> --by <persona-id> [--scope full]`
  - `glimmer impact <rokb> <node-id> [--json]`
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Optional

import yaml

from glimmer.tools.validate import iter_sidecar_paths, read_sidecar

SUP_MAP = str.maketrans("¹²³⁴⁵⁶⁷⁸⁹", "123456789")
FROZEN_STATUSES = {"submitted", "accepted", "published"}
VISIBILITY_RANK = {"public": 0, "collab-approved": 1, "local-private": 2}


@dataclass
class LintIssue:
    severity: str       # FAIL | WARN | NOTICE | INFO
    code: str
    node_id: str
    target_id: Optional[str]
    message: str


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_pin_matches(pinned: Any, live_hex64: str) -> bool:
    """Compare a 64-hex (or `sha256:<64-hex>`) pin, accepting legacy 12-hex pins on read."""
    if not isinstance(pinned, str) or not pinned.strip():
        return False
    p = pinned.strip().lower()
    if p.startswith("sha256:"):
        p = p[7:]
    live = live_hex64.lower()
    if len(p) == 64:
        return p == live
    if len(p) == 12 and re.fullmatch(r"[0-9a-f]{12}", p):
        return live.startswith(p)
    return False


_RUN_VOLATILE_RESULT_KEYS = frozenset({"attempts", "replay-verdict", "validation-gate", "run-at"})


def _canonical_node_hash(fm: dict[str, Any], body: str) -> str:
    """Deterministic 64-hex SHA-256 content hash excluding mutable hash/attestation/attempt stamps."""
    excluded = {"provenance-hash", "attestations", "modified"}
    if fm.get("type") == "run-record":
        excluded |= _RUN_VOLATILE_RESULT_KEYS
    clean_fm = {
        k: v
        for k, v in fm.items()
        if k not in excluded
    }
    blob = json.dumps({"fm": clean_fm, "body": body.strip()}, sort_keys=True, default=str).encode("utf-8")
    return _sha256_hex(blob)


def _load_graph(rokb: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Path]]:
    """Load all sidecar nodes in an RO-KB directory."""
    nodes: dict[str, dict[str, Any]] = {}
    paths: dict[str, Path] = {}
    for p in iter_sidecar_paths(rokb):
        try:
            fm, body = read_sidecar(p)
        except Exception:
            continue
        if not isinstance(fm, dict) or not fm.get("id"):
            continue
        nid = str(fm["id"])
        nodes[nid] = {"fm": fm, "body": body, "path": p}
        paths[nid] = p
    return nodes, paths


def _upstream_ids(fm: dict[str, Any]) -> list[str]:
    """Collect direct upstream dependency IDs from pins, edges, and relational fields."""
    out: list[str] = []
    for pin in fm.get("upstream-pins") or []:
        if isinstance(pin, dict) and pin.get("id"):
            out.append(str(pin["id"]))
        elif isinstance(pin, str):
            out.append(pin)
    for edge in fm.get("edges") or []:
        if isinstance(edge, dict) and edge.get("target"):
            etype = str(edge.get("type", ""))
            if etype in {
                "based-on", "derives-from", "cites-finding", "cites-derivative",
                "cites-concept", "cites-method", "cites-dataset", "cites",
                "aggregates", "addresses-concept", "supports", "challenges",
                "contradicts", "extends", "overlaps-with",
                "consumes", "regenerated-by", "produced-by", "reruns",
            }:
                out.append(str(edge["target"]))
    for rel_key in ("based-on", "derives-from", "produced-by", "method", "inputs"):
        val = fm.get(rel_key)
        if isinstance(val, str):
            out.append(val)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    ref_id = item.get("node") or item.get("id")
                    if ref_id:
                        out.append(str(ref_id))
    for rid in fm.get("references") or []:
        if isinstance(rid, str):
            out.append(rid)
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for x in out:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def compute_effective_hashes(nodes: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Compute transitive Merkle effective-hash for every node (cycle-safe)."""
    own_hashes = {nid: _canonical_node_hash(d["fm"], d["body"]) for nid, d in nodes.items()}
    memo: dict[str, str] = {}

    def resolve(nid: str, stack: set[str]) -> str:
        if nid in memo:
            return memo[nid]
        if nid in stack or nid not in nodes:
            return own_hashes.get(nid, "")
        stack.add(nid)
        # Publications should not include upstream pins in their own content hash for self-attestation,
        # but non-publication upstream nodes form a transitive Merkle DAG!
        ntype = str(nodes[nid]["fm"].get("type", ""))
        if ntype == "publication":
            h = own_hashes[nid]
        else:
            parents = [p for p in _upstream_ids(nodes[nid]["fm"]) if p in nodes and p != nid]
            parent_hashes = sorted(f"{p}:{resolve(p, stack)}" for p in parents)
            payload = {"own": own_hashes[nid], "parents": parent_hashes}
            h = _sha256_hex(json.dumps(payload, sort_keys=True).encode("utf-8"))
        stack.remove(nid)
        memo[nid] = h
        return h

    for nid in nodes:
        resolve(nid, set())
    return memo


def _extract_typed_numbers(text: str) -> list[tuple[str, str, float]]:
    """Extract (token, metric_family, value) from prose.

    Metric families prevent accidental cross-matching (e.g. r=0.79 matching dz=0.79).
    """
    found: list[tuple[str, str, float]] = []
    specs = [
        ("pct",   r"(\d+\.\d+)\s*%"),
        ("dz",    r"\bdz\s*=\s*[+−-]?(\d+\.\d+)"),
        ("r",     r"(?<![A-Za-z])r\s*=\s*[+−-]?(\d+\.\d+)"),
        ("rho",   r"(?:ρ|rho)\s*=\s*[+−-]?(\d+\.\d+)"),
        ("t",     r"(?<![A-Za-z])t\s*=\s*[+−-]?(\d+\.\d+)"),
        ("idiff", r"\bIdiff\s*=\s*[+−-]?(\d+\.\d+)"),
    ]
    for family, pat in specs:
        for m in re.finditer(pat, text):
            found.append((m.group(0), family, float(m.group(1))))
    return found


def _key_matches_family(key: str, family: str) -> bool:
    kl = key.lower()
    if family == "pct":
        return "pct" in kl or "r2" in kl or "percent" in kl or "rate" in kl
    if family == "dz":
        return "dz" in kl or "cohen" in kl
    if family == "r":
        return kl.endswith("_r") or "_r_" in kl or kl.startswith("r_") or "corr" in kl or "procrustes" in kl
    if family == "rho":
        return "rho" in kl or "spearman" in kl
    if family == "t":
        return kl.endswith("_t") or "paired_t" in kl or kl == "t" or "_t_" in kl
    if family == "idiff":
        return "idiff" in kl
    return True


def _matches_with_rounding(prose_val: float, canonical_val: float, token: str) -> bool:
    m = re.search(r"\.(\d+)", token)
    dp = len(m.group(1)) if m else 0
    return abs(round(abs(canonical_val), dp) - abs(prose_val)) <= (0.5 * (10 ** -dp) + 1e-9)


def lint_publication(
    pub_id: str,
    nodes: dict[str, dict[str, Any]],
    eff_hashes: dict[str, str],
) -> list[LintIssue]:
    issues: list[LintIssue] = []
    entry = nodes[pub_id]
    fm = entry["fm"]
    body = entry["body"]
    own_hash = _canonical_node_hash(fm, body)

    pub_status = str(fm.get("pub-status", "draft"))
    snapshot_policy = str(
        fm.get("snapshot-policy") or ("frozen" if pub_status in FROZEN_STATUSES else "mutable")
    )
    pub_vis = str(fm.get("visibility", "public"))
    pub_vis_rank = VISIBILITY_RANK.get(pub_vis, 0)

    elected_map: dict[tuple[str, str], dict[str, Any]] = {}
    for ec in fm.get("elected-challenges") or []:
        if isinstance(ec, dict) and ec.get("target") and ec.get("rule"):
            elected_map[(str(ec["target"]), str(ec["rule"]))] = ec

    # 1. Human verification & authorship attestation check
    atts = fm.get("attestations") or []
    if not atts:
        issues.append(LintIssue("FAIL", "MISSING_ATTESTATION", pub_id, None,
                                "Written artifact has zero authorship/verification attestations."))
    else:
        human_ver = [
            a for a in atts
            if isinstance(a, dict)
            and a.get("role") == "verified"
            and not str(a.get("persona", "")).startswith("agent-")
        ]
        if not human_ver:
            issues.append(LintIssue("FAIL", "NO_HUMAN_VERIFIER", pub_id, None,
                                    "No human 'verified' attestation found (agent-only or authored-only)."))
        elif not any(_hash_pin_matches(a.get("target-hash"), own_hash) for a in human_ver):
            last_v = human_ver[-1]
            issues.append(LintIssue("WARN", "UNVERIFIED_EDIT", pub_id, str(last_v.get("persona")),
                                    f"Modified since last verification by {last_v.get('persona')} "
                                    f"(pinned {last_v.get('target-hash')} != live {own_hash})."))
        for a in atts:
            if isinstance(a, dict):
                who = str(a.get("persona", ""))
                if who and not who.startswith("agent-") and who not in nodes:
                    issues.append(LintIssue("FAIL", "UNKNOWN_PERSONA", pub_id, who,
                                            f"Attestation persona '{who}' does not resolve to a graph node."))

    # 2. Upstream transitive freshness + firewall monotonicity + metric harvest
    pinned_ids: list[str] = []
    canonical_metrics: list[tuple[str, str, float]] = []
    for pin in fm.get("upstream-pins") or []:
        if isinstance(pin, str):
            tid, pinned_h = pin, None
        elif isinstance(pin, dict):
            tid = str(pin.get("id", ""))
            pinned_h = pin.get("effective-hash") or pin.get("provenance-hash")
        else:
            continue
        if not tid:
            continue
        pinned_ids.append(tid)
        if tid not in nodes:
            issues.append(LintIssue("FAIL", "BROKEN_UPSTREAM_PIN", pub_id, tid,
                                    f"Pinned upstream node '{tid}' does not exist in graph."))
            continue
        tfm = nodes[tid]["fm"]
        tvis = str(tfm.get("visibility", "public"))
        if VISIBILITY_RANK.get(tvis, 0) > pub_vis_rank:
            issues.append(LintIssue("FAIL", "FIREWALL_VIOLATION", pub_id, tid,
                                    f"Artifact '{pub_id}' (visibility={pub_vis}) pins restricted node '{tid}' (visibility={tvis})."))
        live_h = eff_hashes[tid]
        if pinned_h and not _hash_pin_matches(pinned_h, live_h):
            sev = "INFO" if snapshot_policy == "frozen" else "FAIL"
            code = "NEWER_EVIDENCE_AVAILABLE" if snapshot_policy == "frozen" else "STALE_UPSTREAM"
            issues.append(LintIssue(sev, code, pub_id, tid,
                                    f"Upstream '{tid}' transitive hash changed ({pinned_h} -> {live_h})."))
        for mk, mv in (tfm.get("canonical-metrics") or {}).items():
            if isinstance(mv, (int, float)):
                canonical_metrics.append((tid, str(mk), float(mv)))

    # Also include direct graph edges to concepts/findings/derivatives in cohesion scope
    for uid in _upstream_ids(fm):
        if uid not in pinned_ids and uid in nodes:
            pinned_ids.append(uid)
            tfm = nodes[uid]["fm"]
            tvis = str(tfm.get("visibility", "public"))
            if VISIBILITY_RANK.get(tvis, 0) > pub_vis_rank:
                issues.append(LintIssue("FAIL", "FIREWALL_VIOLATION", pub_id, uid,
                                        f"Artifact '{pub_id}' (visibility={pub_vis}) links restricted node '{uid}' (visibility={tvis})."))
            for mk, mv in (tfm.get("canonical-metrics") or {}).items():
                if isinstance(mv, (int, float)):
                    canonical_metrics.append((uid, str(mk), float(mv)))

    # 3. Terminology, scope-guards, null-finding guards & elected challenges (with target-hash expiry!)
    for tid in pinned_ids:
        if tid not in nodes:
            continue
        tfm = nodes[tid]["fm"]
        live_th = eff_hashes[tid]
        for alias in tfm.get("deprecated-aliases") or []:
            if alias and re.search(re.escape(str(alias)), body, flags=re.IGNORECASE):
                issues.append(LintIssue("FAIL", "DEPRECATED_ALIAS", pub_id, tid,
                                        f"Deprecated alias '{alias}' (from {tid}) appears in artifact prose."))
        guards = list(tfm.get("scope-guards") or []) + list(tfm.get("null-or-negative-claims") or [])
        for guard in guards:
            if not isinstance(guard, dict) or not guard.get("pattern"):
                continue
            gid = str(guard.get("id", "unnamed-guard"))
            m = re.search(str(guard["pattern"]), body, flags=re.IGNORECASE)
            if not m:
                continue
            ec = elected_map.get((tid, gid))
            if ec:
                ec_hash = ec.get("target-hash")
                if ec_hash and not _hash_pin_matches(ec_hash, live_th):
                    issues.append(LintIssue("FAIL", "STALE_CHALLENGE_ELECTION", pub_id, tid,
                                            f"Elected challenge to {tid}:{gid} expired (pinned {ec_hash} != live {live_th}); re-confirm rationale."))
                else:
                    issues.append(LintIssue("NOTICE", "ELECTED_CHALLENGE", pub_id, tid,
                                            f"Elected challenge to {tid}:{gid} (by {ec.get('elected-by')}): {ec.get('rationale')}"))
            else:
                issues.append(LintIssue("FAIL", "COHESION_SCOPE_OR_NULL_CONFLICT", pub_id, tid,
                                        f"Matched '{m.group(0)}' violating {tid}:{gid} — {guard.get('reason', '')} "
                                        f"(revise prose or add an explicit elected-challenges entry)."))

    # 3b. v0.9.1 Hardening Guards: fail-closed execution gate, empty/degenerate columns & QC construct shortcuts
    degenerate_cols: set[str] = set()
    covariate_only_vars: dict[str, str] = {}   # var_name -> concept_id
    for nid_all, ndata in nodes.items():
        nfm = ndata["fm"]
        ntype = nfm.get("type")
        if ntype == "dataset":
            for dc in nfm.get("degenerate-columns") or []:
                degenerate_cols.add(str(dc))
            for col_name, cinfo in (nfm.get("column-stats") or {}).items():
                if isinstance(cinfo, dict):
                    nn = cinfo.get("non_null_n", 1)
                    nu = cinfo.get("nunique", 2)
                    if (isinstance(nn, (int, float)) and nn <= 0) or (isinstance(nu, (int, float)) and nu < 2):
                        degenerate_cols.add(str(col_name))
        elif ntype == "concept" and nid_all in pinned_ids:
            for qv in nfm.get("covariate-only-variables") or []:
                covariate_only_vars[str(qv)] = nid_all

    for tid in pinned_ids:
        if tid not in nodes:
            continue
        tfm = nodes[tid]["fm"]
        # Fail-closed execution gate: never allow findings/prose backed by a failed derivative!
        exec_status = str(tfm.get("execution-status", "")).lower()
        exit_code = tfm.get("exit-code")
        if exec_status == "failed" or (isinstance(exit_code, int) and exit_code != 0):
            issues.append(LintIssue(
                "FAIL", "EXECUTION_FAILED_UNBLOCKED", pub_id, tid,
                f"Upstream '{tid}' failed execution (execution-status={exec_status or 'n/a'}, exit-code={exit_code}); "
                f"downstream prose/finding emission must fail closed.",
            ))
        # Degenerate / all-NaN column & QC-shortcut construct guard on tested variables
        tested_vars = [str(v) for v in (tfm.get("tested-variables") or [])]
        for tv in tested_vars:
            if tv in degenerate_cols:
                issues.append(LintIssue(
                    "FAIL", "DEGENERATE_COLUMN_USED", pub_id, tid,
                    f"Upstream '{tid}' tested degenerate/all-NaN column '{tv}' flagged in dataset schema.",
                ))
            if tv in covariate_only_vars:
                cid = covariate_only_vars[tv]
                ec = elected_map.get((cid, "construct-qc-guard"))
                if ec and (not ec.get("target-hash") or _hash_pin_matches(ec.get("target-hash"), eff_hashes[cid])):
                    issues.append(LintIssue(
                        "NOTICE", "ELECTED_CHALLENGE", pub_id, cid,
                        f"Elected construct exception for covariate-only variable '{tv}' ({ec.get('rationale')}).",
                    ))
                else:
                    issues.append(LintIssue(
                        "FAIL", "CONSTRUCT_QC_SHORTCUT", pub_id, cid,
                        f"Upstream '{tid}' promoted covariate/QC variable '{tv}' (guarded by {cid}) as a primary discovery target.",
                    ))

    # 4. Typed canonical number verification + explicit claim-bindings (with visibility & execution firewall)
    for binding in fm.get("claim-bindings") or []:
        if not isinstance(binding, dict):
            continue
        src = str(binding.get("source", ""))
        bval = binding.get("value")
        if "#" in src and isinstance(bval, (int, float)):
            src_id, mkey = src.split("#", 1)
            if src_id not in nodes:
                issues.append(LintIssue("FAIL", "BROKEN_CLAIM_BINDING", pub_id, src_id,
                                        f"Claim binding source '{src}' node missing."))
            else:
                src_fm = nodes[src_id]["fm"]
                src_vis = str(src_fm.get("visibility", "public"))
                if VISIBILITY_RANK.get(src_vis, 0) > pub_vis_rank:
                    issues.append(LintIssue("FAIL", "FIREWALL_VIOLATION", pub_id, src_id,
                                            f"Artifact '{pub_id}' (visibility={pub_vis}) binds claim to restricted node '{src_id}' (visibility={src_vis})."))
                src_exec = str(src_fm.get("execution-status", "")).lower()
                src_exit = src_fm.get("exit-code")
                if src_exec == "failed" or (isinstance(src_exit, int) and src_exit != 0):
                    issues.append(LintIssue("FAIL", "EXECUTION_FAILED_UNBLOCKED", pub_id, src_id,
                                            f"Claim binding source '{src_id}' failed execution (execution-status={src_exec or 'n/a'}, exit-code={src_exit})."))
                cmetrics = src_fm.get("canonical-metrics") or {}
                if mkey not in cmetrics:
                    issues.append(LintIssue("FAIL", "BROKEN_CLAIM_BINDING", pub_id, src_id,
                                            f"Claim binding key '{mkey}' missing in '{src_id}'."))
                elif not _matches_with_rounding(float(bval), float(cmetrics[mkey]), str(bval)):
                    issues.append(LintIssue("FAIL", "CLAIM_BINDING_MISMATCH", pub_id, src_id,
                                            f"Bound claim '{binding.get('label', mkey)}' value {bval} != canonical {cmetrics[mkey]} in {src}."))

    if canonical_metrics:
        for token, family, val in _extract_typed_numbers(body):
            fam_pool = [(tid, k, cv) for tid, k, cv in canonical_metrics if _key_matches_family(k, family)]
            if not any(_matches_with_rounding(val, cv, token) for _, _, cv in fam_pool):
                issues.append(LintIssue("FAIL", "UNGROUNDED_OR_DRIFTED_NUMBER", pub_id, None,
                                        f"Statistic '{token}' (family={family}) matches no canonical metric in pinned upstream nodes."))

    # 5. Reference provenance, metadata completeness & citation ordering ([@citekey] + AMA superscripts)
    refs = [str(r) for r in (fm.get("references") or [])]
    citekey_to_ref: dict[str, str] = {}
    for rid in refs:
        if rid not in nodes:
            issues.append(LintIssue("FAIL", "BROKEN_REFERENCE", pub_id, rid,
                                    f"Reference node '{rid}' does not exist in graph."))
            continue
        rfm = nodes[rid]["fm"]
        if rfm.get("citekey"):
            citekey_to_ref[str(rfm["citekey"])] = rid
        missing = [f for f in ("authors", "year", "title", "venue") if not rfm.get(f)]
        if not (rfm.get("doi") or rfm.get("url")):
            missing.append("doi|url")
        if missing:
            issues.append(LintIssue("WARN", "INCOMPLETE_REFERENCE_META", pub_id, rid,
                                    f"Reference '{rid}' missing metadata: {missing}."))

    # Check [@citekey] citations if used
    at_cites = re.findall(r"@([A-Za-z][A-Za-z0-9_:-]+)", body)
    if at_cites:
        for ck in at_cites:
            if ck not in citekey_to_ref:
                issues.append(LintIssue("FAIL", "DANGLING_CITEKEY", pub_id, None,
                                        f"In-text citation '@{ck}' has no matching reference citekey."))
        cited_rids = {citekey_to_ref[ck] for ck in at_cites if ck in citekey_to_ref}
        for rid in refs:
            if rid not in cited_rids:
                issues.append(LintIssue("WARN", "ORPHAN_REFERENCE", pub_id, rid,
                                        f"Reference '{rid}' listed in frontmatter but never cited via @citekey."))
    elif refs:
        # Fallback: AMA superscript order check (stripping math exponents like R² and 10⁻²⁷)
        clean_body = re.sub(r"R²|10[⁻-][⁰¹²³⁴⁵⁶⁷⁸⁹]+", "", body)
        nums = [int(ch.translate(SUP_MAP)) for ch in re.findall(r"[¹²³⁴⁵⁶⁷⁸⁹]", clean_body)]
        seen_order: list[int] = []
        for n in nums:
            if n not in seen_order:
                seen_order.append(n)
        if seen_order:
            expected = list(range(1, len(seen_order) + 1))
            if seen_order != expected:
                issues.append(LintIssue("FAIL", "CITATION_ORDER_ERROR", pub_id, None,
                                        f"AMA citation order violation: first-appearance {seen_order}, expected {expected}."))
            for idx in range(1, len(refs) + 1):
                if idx not in seen_order:
                    issues.append(LintIssue("WARN", "ORPHAN_REFERENCE", pub_id, refs[idx - 1],
                                            f"Reference #{idx} ('{refs[idx - 1]}') listed but never cited in prose."))
            for n in seen_order:
                if n > len(refs):
                    issues.append(LintIssue("FAIL", "DANGLING_CITATION", pub_id, None,
                                            f"In-text citation [{n}] exceeds reference list length ({len(refs)})."))

    # 6. External submitted artifact record check
    if pub_status in FROZEN_STATUSES and not (fm.get("external-artifacts") or []):
        issues.append(LintIssue("WARN", "MISSING_SUBMISSION_RECORD", pub_id, None,
                                f"pub-status is '{pub_status}' but no external-artifacts (PDF/receipt) are recorded."))

    return issues


def profile_tabular_dataset(csv_path: Path, min_non_null: int = 12) -> dict[str, Any]:
    """Deterministic zero-dependency tabular profiler for dataset-* schema cards (v0.9.1).

    Computes per-column non-null counts and unique counts so autonomous agents never waste
    sessions crashing on all-NaN or constant columns.
    """
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        cols = list(reader.fieldnames or [])
        non_null: dict[str, int] = {c: 0 for c in cols}
        uniques: dict[str, set[str]] = {c: set() for c in cols}
        n_rows = 0
        for row in reader:
            n_rows += 1
            for c in cols:
                val = (row.get(c) or "").strip()
                if val != "" and val.lower() not in ("nan", "na", "null", "none"):
                    non_null[c] += 1
                    if len(uniques[c]) <= 50:
                        uniques[c].add(val)

    col_stats: dict[str, dict[str, Any]] = {}
    degenerate: list[str] = []
    usable: list[str] = []
    for c in cols:
        nn = non_null[c]
        nu = len(uniques[c])
        is_deg = (nn < min_non_null) or (nu < 2)
        col_stats[c] = {"non_null_n": nn, "nunique": nu, "usable": not is_deg}
        if is_deg:
            degenerate.append(c)
        else:
            usable.append(c)
    return {
        "n_rows": n_rows,
        "column_stats": col_stats,
        "degenerate_columns": degenerate,
        "usable_columns": usable,
    }


def preflight_hypothesis(
    rokb: Path,
    predictor: str,
    outcome: str,
    covariates: list[str],
    *,
    allow_qc_targets: bool = False,
) -> list[LintIssue]:
    """Pre-execution autonomous agent gate (v0.9.1): catches bad/empty columns, QC shortcuts, and missing controls."""
    nodes, _ = _load_graph(rokb)
    issues: list[LintIssue] = []

    known_cols: set[str] = set()
    degenerate_cols: set[str] = set()
    covariate_only: dict[str, str] = {}
    required_covs: dict[str, str] = {}

    for nid, ndata in nodes.items():
        nfm = ndata["fm"]
        ntype = nfm.get("type")
        if ntype == "dataset":
            cstats = nfm.get("column-stats") or {}
            known_cols.update(str(k) for k in cstats.keys())
            for dc in nfm.get("degenerate-columns") or []:
                degenerate_cols.add(str(dc))
            for k, info in cstats.items():
                if isinstance(info, dict) and (not info.get("usable", True) or info.get("non_null_n", 1) <= 0 or info.get("nunique", 2) < 2):
                    degenerate_cols.add(str(k))
        elif ntype == "concept":
            for qv in nfm.get("covariate-only-variables") or []:
                covariate_only[str(qv)] = nid
            for rc in nfm.get("required-covariates") or []:
                required_covs[str(rc)] = nid

    if predictor == outcome:
        issues.append(LintIssue("FAIL", "SELF_PREDICTION", "preflight", None,
                                f"Predictor and outcome are identical ('{predictor}')."))
    for role, col in (("predictor", predictor), ("outcome", outcome)):
        if known_cols and col not in known_cols:
            issues.append(LintIssue("FAIL", "UNKNOWN_COLUMN", "preflight", None,
                                    f"Proposed {role} '{col}' does not exist in dataset schema."))
        elif col in degenerate_cols:
            issues.append(LintIssue("FAIL", "DEGENERATE_COLUMN_USED", "preflight", None,
                                    f"Proposed {role} '{col}' is empty/constant (non_null_n too low or nunique < 2); pick a usable column."))
        if not allow_qc_targets and col in covariate_only:
            issues.append(LintIssue("FAIL", "CONSTRUCT_QC_SHORTCUT", "preflight", covariate_only[col],
                                    f"Proposed {role} '{col}' is a QC/nuisance covariate (guarded by {covariate_only[col]}), not a substantive discovery target."))

    cov_lower = {c.lower() for c in covariates}
    tested_lower = {predictor.lower(), outcome.lower()}
    for rc, cid in required_covs.items():
        if rc.lower() not in cov_lower and rc.lower() not in tested_lower:
            issues.append(LintIssue("FAIL", "MISSING_REQUIRED_COVARIATE", "preflight", cid,
                                    f"Required control covariate '{rc}' (from {cid}) missing from covariates={covariates}."))

    return issues


def compute_impact(rokb: Path, node_id: str) -> dict[str, Any]:
    """Compute transitive reverse-edge co-dependency blast radius + personas to notify."""
    nodes, _ = _load_graph(rokb)
    if node_id not in nodes:
        raise KeyError(f"Node '{node_id}' not found in {rokb}")

    rev: dict[str, set[str]] = defaultdict(set)
    for nid, data in nodes.items():
        for up in _upstream_ids(data["fm"]):
            if up in nodes and up != nid:
                rev[up].add(nid)

    visited: set[str] = set()
    depth: dict[str, int] = {}
    q: deque[tuple[str, int]] = deque([(node_id, 0)])
    while q:
        cur, d = q.popleft()
        for nxt in sorted(rev.get(cur, set())):
            if nxt not in visited:
                visited.add(nxt)
                depth[nxt] = d + 1
                q.append((nxt, d + 1))

    notify: set[str] = set()
    for target in [node_id] + sorted(visited):
        for att in nodes[target]["fm"].get("attestations") or []:
            if isinstance(att, dict) and att.get("persona") and not str(att["persona"]).startswith("agent-"):
                notify.add(str(att["persona"]))

    return {
        "source_node": node_id,
        "impacted_count": len(visited),
        "impacted_nodes": [
            {"id": nid, "type": nodes[nid]["fm"].get("type"), "hops": depth[nid]}
            for nid in sorted(visited, key=lambda x: (depth[x], x))
        ],
        "notify_personas": sorted(notify),
    }


def stamp_verification(rokb: Path, node_id: str, persona_id: str, scope: str = "full") -> dict[str, Any]:
    """Stamp a fresh human verification attestation matching the node's live canonical hash."""
    nodes, paths = _load_graph(rokb)
    if node_id not in nodes:
        raise KeyError(f"Node '{node_id}' not found in {rokb}")
    if persona_id.startswith("agent-"):
        raise ValueError("Human verification attestation cannot use an agent-* identifier.")
    if persona_id not in nodes:
        raise KeyError(f"Persona '{persona_id}' not found in {rokb}")

    entry = nodes[node_id]
    fm = dict(entry["fm"])
    body = entry["body"]
    eff = compute_effective_hashes(nodes)
    target_hash = _canonical_node_hash(fm, body) if fm.get("type") == "publication" else eff[node_id]

    atts = list(fm.get("attestations") or [])
    stamp = {
        "persona": persona_id,
        "role": "verified",
        "scope": scope,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "target-hash": target_hash,
    }
    atts.append(stamp)
    fm["attestations"] = atts

    # Also refresh upstream-pins if this is a publication
    if fm.get("type") == "publication" and fm.get("upstream-pins"):
        refreshed = []
        for pin in fm["upstream-pins"]:
            if isinstance(pin, dict) and pin.get("id") in eff:
                p2 = dict(pin)
                p2["effective-hash"] = eff[pin["id"]]
                refreshed.append(p2)
            else:
                refreshed.append(pin)
        fm["upstream-pins"] = refreshed

    p = paths[node_id]
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    out_text = f"---\n{yaml_text}\n---\n\n{body.lstrip()}" if body.strip() else f"---\n{yaml_text}\n---\n"
    p.write_text(out_text, encoding="utf-8")
    return {"node_id": node_id, "verified_by": persona_id, "scope": scope, "target_hash": target_hash}


def main_lint(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="glimmer lint", description="Lint written-artifact nodes against the live Glimmer graph.")
    ap.add_argument("rokb", help="path to RO-KB directory")
    ap.add_argument("node_id", nargs="?", default=None, help="optional single publication node id to lint")
    ap.add_argument("--strict", action="store_true", help="treat WARN issues as non-zero exit")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    rokb = Path(args.rokb).resolve()
    nodes, _ = _load_graph(rokb)
    eff = compute_effective_hashes(nodes)

    targets = [args.node_id] if args.node_id else [
        nid for nid, d in sorted(nodes.items())
        if d["fm"].get("type") == "publication" and d["fm"].get("role", "project-output") != "external-reference"
    ]

    all_issues: list[LintIssue] = []
    for tid in targets:
        if tid not in nodes:
            all_issues.append(LintIssue("FAIL", "NODE_NOT_FOUND", tid, None, f"Node '{tid}' not found in {rokb}."))
            continue
        all_issues.extend(lint_publication(tid, nodes, eff))

    fails = sum(1 for i in all_issues if i.severity == "FAIL")
    warns = sum(1 for i in all_issues if i.severity == "WARN")
    notices = sum(1 for i in all_issues if i.severity in ("NOTICE", "INFO"))

    if args.as_json:
        print(json.dumps({
            "rokb": str(rokb),
            "checked": targets,
            "summary": {"fail": fails, "warn": warns, "notice": notices},
            "issues": [asdict(i) for i in all_issues],
        }, indent=2))
    else:
        status = "PASS" if fails == 0 and (not args.strict or warns == 0) else "FAIL"
        print(f"glimmer lint ({len(targets)} artifact(s)): {status} — FAIL={fails}, WARN={warns}, NOTICE={notices}")
        for it in all_issues:
            print(f"  [{it.severity:6s}] {it.code:31s} | {it.node_id} -> {it.target_id} | {it.message}")

    if fails > 0:
        return 1
    if args.strict and warns > 0:
        return 2
    return 0


def main_verify(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="glimmer verify", description="Stamp a human verification attestation pinned to the node's live hash.")
    ap.add_argument("rokb", help="path to RO-KB directory")
    ap.add_argument("node_id", help="node ID to verify")
    ap.add_argument("--by", required=True, dest="persona_id", help="human persona-* node ID")
    ap.add_argument("--scope", default="full", choices=["full", "numbers", "prose", "methods"])
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    res = stamp_verification(Path(args.rokb).resolve(), args.node_id, args.persona_id, args.scope)
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Verified {res['node_id']} by {res['verified_by']} (scope={res['scope']}, target-hash={res['target_hash']})")
    return 0


def main_impact(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="glimmer impact", description="Compute co-dependency blast radius and humans to notify.")
    ap.add_argument("rokb", help="path to RO-KB directory")
    ap.add_argument("node_id", help="upstream node ID")
    ap.add_argument("--json", action="store_true", dest="as_json")
    args = ap.parse_args(argv)
    res = compute_impact(Path(args.rokb).resolve(), args.node_id)
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Impact of {res['source_node']}: {res['impacted_count']} downstream node(s)")
        for item in res["impacted_nodes"]:
            print(f"  +{item['hops']} hop(s): {item['id']} ({item['type']})")
        print(f"Notify personas: {', '.join(res['notify_personas']) or '(none)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main_lint())
