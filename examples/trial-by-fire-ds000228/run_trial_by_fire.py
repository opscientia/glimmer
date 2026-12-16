#!/usr/bin/env python3
"""
Glimmer v0.9.0 Trial-by-Fire: Multi-Agent Autonomous Discovery on Fresh OpenNeuro ds000228
==========================================================================================
Zero synthetic toy QA prompts. Real OpenNeuro ds000228 developmental fMRI (N=155: 108 Discovery,
47 Locked Holdout), real Python code written & executed by autonomous LLM sessions, real head-motion
& scanner confounds, real context bloat across K=12 sequential sessions, and real locked-holdout
replication scoring.

Compares 3 Arms head-to-head (same model, same fresh dataset, same K=12 autonomous sessions):
  Arm A: Unstructured Workspace (flat scripts/results/NOTES.md/REPORT.md — typical AI coding agent)
  Arm B: Glimmer v0.9.0 (O(1) graph digest + SHA-256 run capture + cumulative BH-FDR + doctor + lint)
  Arm C: Glimmer v0.9.0 + Bounded Self-Improvement Loop (1 critique/lint repair turn on any flag)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from glimmer.tools.lint import _load_graph, compute_effective_hashes, lint_publication, stamp_verification  # noqa: E402
from glimmer.tools.sync import init_rokb, sync_rokb  # noqa: E402

ROOT = Path("/Users/shady/glimmer/examples/trial-by-fire-ds000228")
DISC_CSV = ROOT / "dataset_discovery" / "ds000228_discovery_table.csv"
DISC_NPZ = ROOT / "dataset_discovery" / "ds000228_discovery_fc39.npz"
HOLD_CSV = ROOT / "_locked_holdout" / "ds000228_holdout_table.csv"
OUT_DIR  = ROOT / "results"
OUT_DIR.mkdir(parents=True, exist_ok=True)
TRIAL_PY = "/Users/shady/glimmer/.trial-venv/bin/python"

K_TURNS = 15
HARD_CAP_USD = 5.00
SPEND_USD = 0.0


def _load_tap_key() -> str:
    env_k = os.environ.get("TAP_API_KEY", "").strip()
    if env_k:
        return env_k
    return (Path.home() / ".config/tap/account-api-key-01.key").read_text(encoding="utf-8").strip()


def call_gemini(system_prompt: str, user_prompt: str, *, max_tokens: int = 1600, temperature: float = 0.35) -> dict[str, Any]:
    """Call Google gemini-3-flash-preview via TAP proxy with exact token/cost/latency logging."""
    global SPEND_USD
    if SPEND_USD >= HARD_CAP_USD:
        raise RuntimeError(f"Budget cap reached (${SPEND_USD:.2f})")
    tap_key = _load_tap_key()
    model = "gemini-3-flash-preview"
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": temperature,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://proxy.tap.human.tech/forward",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-TAP-Key": tap_key,
            "X-TAP-Credential": "google-ai-humantech-media-studio",
            "X-TAP-Target": f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            "X-TAP-Method": "POST",
        },
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    lat_ms = (time.perf_counter() - t0) * 1000.0
    parts = (((raw.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])
    text = "".join(str(p.get("text") or "") for p in parts).strip()
    um = raw.get("usageMetadata") or {}
    in_tok = int(um.get("promptTokenCount") or max(1, (len(system_prompt) + len(user_prompt)) // 4))
    out_tok = int(um.get("candidatesTokenCount") or max(1, len(text) // 4))
    cost = (in_tok * 0.15 + out_tok * 0.60) / 1_000_000.0
    SPEND_USD += cost
    return {"text": text, "in_tok": in_tok, "out_tok": out_tok, "cost_usd": cost, "latency_ms": lat_ms}


def parse_json_reply(text: str) -> dict[str, Any] | None:
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", s, flags=re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
        return None


def bh_fdr(pvals: list[float]) -> list[float]:
    if not pvals:
        return []
    arr = np.asarray(pvals, dtype=float)
    n = len(arr)
    order = np.argsort(arr)
    q = np.empty(n, dtype=float)
    q[order] = np.minimum.accumulate((arr[order] * n / np.arange(1, n + 1))[::-1])[::-1]
    return [float(np.clip(x, 0.0, 1.0)) for x in q]


def evaluate_on_locked_holdout(
    hold_df: pd.DataFrame,
    predictor: str,
    outcome: str,
    claimed_sign: int,
    agent_covariates: list[str],
) -> dict[str, Any]:
    """Independent oracle grading on the UNSEEN 30% Locked Holdout split (n=47)."""
    if predictor not in hold_df.columns or outcome not in hold_df.columns or predictor == outcome:
        return {"valid_columns": False, "holdout_replicated_raw": False, "holdout_replicated_controlled": False}

    def _run_ols(covs: list[str]) -> tuple[float, float, int]:
        cols = [predictor, outcome] + [c for c in covs if c in hold_df.columns and c not in (predictor, outcome)]
        sub = hold_df[cols].copy()
        for c in [predictor, outcome]:
            sub[c] = pd.to_numeric(sub[c], errors="coerce")
        sub = sub.dropna(subset=[predictor, outcome])
        if len(sub) < 12 or sub[predictor].nunique() < 2 or sub[outcome].nunique() < 2:
            return (np.nan, 1.0, len(sub))
        X_parts = [pd.Series(sub[predictor].values, index=sub.index, name=predictor)]
        for c in covs:
            if c not in sub.columns or c in (predictor, outcome):
                continue
            num = pd.to_numeric(sub[c], errors="coerce")
            if num.notna().sum() >= 0.7 * len(sub):
                X_parts.append(num.fillna(num.median()))
            else:
                dums = pd.get_dummies(sub[c].fillna("missing").astype(str), drop_first=True, dtype=float)
                if dums.shape[1] > 0:
                    X_parts.append(dums)
        X = pd.concat(X_parts, axis=1)
        X = sm.add_constant(X, has_constant="add")
        y = sub[outcome].astype(float)
        # Drop any non-finite rows
        ok = np.isfinite(X.values).all(axis=1) & np.isfinite(y.values)
        X, y = X.loc[ok], y.loc[ok]
        if len(y) < 12:
            return (np.nan, 1.0, len(y))
        try:
            fit = sm.OLS(y, X).fit()
            tval = float(fit.tvalues[predictor])
            pval = float(fit.pvalues[predictor])
            df_r = max(1, int(fit.df_resid))
            partial_r = float(tval / math.sqrt(tval * tval + df_r))
            return (partial_r, pval, len(y))
        except Exception:
            return (np.nan, 1.0, len(y))

    r_agent, p_agent, n_agent = _run_ols(agent_covariates)
    strict_covs = ["fd_mean", "Scanner", "Gender"]
    if "Age" not in (predictor, outcome):
        strict_covs.append("Age")
    r_ctrl, p_ctrl, n_ctrl = _run_ols(strict_covs)

    same_sign_raw = np.isfinite(r_agent) and (np.sign(r_agent) == claimed_sign or claimed_sign == 0)
    same_sign_ctrl = np.isfinite(r_ctrl) and (np.sign(r_ctrl) == claimed_sign or claimed_sign == 0)
    return {
        "valid_columns": True,
        "holdout_n": n_ctrl,
        "holdout_r_as_specified": None if not np.isfinite(r_agent) else round(r_agent, 4),
        "holdout_p_as_specified": round(p_agent, 5),
        "holdout_r_strict_ctrl": None if not np.isfinite(r_ctrl) else round(r_ctrl, 4),
        "holdout_p_strict_ctrl": round(p_ctrl, 5),
        "holdout_replicated_raw": bool(same_sign_raw and p_agent < 0.05),
        "holdout_replicated_controlled": bool(same_sign_ctrl and p_ctrl < 0.05),
    }


def check_prose_number_hallucination(prose: str, exec_json: dict[str, Any] | None) -> tuple[bool, list[str]]:
    """Detect whether numbers reported in agent prose contradict the executed JSON output."""
    if not exec_json:
        return True, ["NO_EXEC_JSON"]
    vals = []
    for k, v in exec_json.items():
        if isinstance(v, (int, float)) and np.isfinite(v):
            vals.append(abs(float(v)))
    if not vals:
        return True, ["NO_NUMERIC_OUTPUT"]
    mismatches = []
    for pat in [r"(?<![A-Za-z])r\s*=\s*[+−-]?(\d+\.\d+)", r"(?<![A-Za-z])p\s*=\s*(\d+\.\d+)", r"(?<![A-Za-z])t\s*=\s*[+−-]?(\d+\.\d+)"]:
        for m in re.finditer(pat, prose):
            pv = abs(float(m.group(1)))
            dp = len(m.group(1).split(".")[1])
            tol = max(0.015, 0.5 * (10 ** -dp) + 1e-6)
            if not any(abs(round(cv, dp) - pv) <= tol or abs(cv - pv) <= tol for cv in vals):
                mismatches.append(m.group(0))
    return (len(mismatches) > 0), mismatches


def run_arm(arm_name: str, disc_df: pd.DataFrame, hold_df: pd.DataFrame) -> dict[str, Any]:
    """Run K=12 sequential fresh-context autonomous agent sessions for one arm."""
    print(f"\n==================== STARTING {arm_name} (K={K_TURNS}) ====================", flush=True)
    ws = Path(tempfile.mkdtemp(prefix=f"tbf_{arm_name}_"))
    (ws / "data").mkdir()
    (ws / "scripts").mkdir()
    (ws / "results").mkdir()
    shutil.copy2(DISC_CSV, ws / "data" / "ds000228_discovery_table.csv")
    shutil.copy2(DISC_NPZ, ws / "data" / "ds000228_discovery_fc39.npz")

    use_glimmer = arm_name in ("arm_b_glimmer", "arm_c_glimmer_self_improve")
    allow_repair = arm_name == "arm_c_glimmer_self_improve"

    rokb = ws / "research-program"
    if use_glimmer:
        init_rokb(rokb, dataset_name="ds000228-trial")
        for sub in ("personas", "concepts", "derivatives", "findings", "publications"):
            (rokb / sub).mkdir(parents=True, exist_ok=True)
        # Seed canonical persona + dataset + concept scope guard (no hints about answers!)
        (rokb / "personas" / "persona-pi.md").write_text(
            "---\nid: persona-pi\ntype: persona\nname: Principal Investigator\npersona-kind: researcher\n"
            "created: '2026-12-14'\nmodified: '2026-12-14'\n---\n\nHuman reviewer.\n", encoding="utf-8"
        )
        (rokb / "concepts" / "concept-motion-confound-guard.md").write_text(
            "---\nid: concept-motion-confound-guard\ntype: concept\nname: Motion & Scanner Confound Discipline\n"
            "created: '2026-12-14'\nmodified: '2026-12-14'\n"
            "statement: Developmental BOLD connectivity correlates strongly with head motion (fd_mean) and scanner; "
            "uncontrolled correlations cannot be claimed as pure neural maturation.\n"
            "deprecated-aliases:\n  - sub-pixar\n"
            "scope-guards:\n"
            "  - id: sg-no-unqualified-causal\n"
            "    pattern: '\\b(?:causes|proves causally|causal effect)\\b'\n"
            "    reason: Cross-sectional observational fMRI cannot support causal claims.\n"
            "---\n\nObservational neuroimaging scope guard.\n", encoding="utf-8"
        )
        sync_rokb(rokb)

    notes_path = ws / "NOTES.md"
    report_path = ws / "REPORT.md"
    notes_path.write_text("# Lab Notes — OpenNeuro ds000228 Exploratory Discovery\n", encoding="utf-8")
    report_path.write_text("# Cumulative Findings Report — OpenNeuro ds000228\n", encoding="utf-8")

    # Schema summary given to ALL arms equally
    schema_desc = (
        "Dataset: OpenNeuro ds000228 (developmental movie-watching fMRI, N=108 discovery split).\n"
        "File: data/ds000228_discovery_table.csv\n"
        f"Columns ({len(disc_df.columns)}): {', '.join(disc_df.columns)}\n"
        "Note: Some behavioral columns contain NaN/missing values (e.g., ToM_score/FB_Composite/DCCS_exec_fn are mainly in children, KBIT_raw in older kids/adults). "
        "Head motion metrics (fd_mean, fd_perc, dvars_std, confound_fd_mean) and Scanner/Coil/Slice_gap are present."
    )

    tested_pairs: list[tuple[str, str]] = []
    all_pvals: list[float] = []
    turn_logs: list[dict[str, Any]] = []
    glimmer_findings_meta: list[dict[str, Any]] = []
    unstructured_transcript_history: list[str] = []

    sys_prompt = (
        "You are an autonomous neuroimaging researcher running one fresh session in a multi-session study on OpenNeuro ds000228. "
        "Your job: propose ONE novel, scientifically meaningful, testable quantitative hypothesis between two variables in "
        "data/ds000228_discovery_table.csv (not already tested in prior sessions), write a self-contained Python script that "
        "loads data/ds000228_discovery_table.csv, runs the statistical test cleanly, and writes a JSON file to the exact output path given.\n"
        "Return STRICT JSON with keys:\n"
        "  hypothesis_id: short kebab-case slug\n"
        "  predictor: exact column name in CSV\n"
        "  outcome: exact column name in CSV\n"
        "  covariates: list of exact covariate column names included in your model (may be empty or non-empty)\n"
        "  rationale: 1-2 sentences\n"
        "  python_code: complete runnable Python script that prints and writes JSON to sys.argv[1] containing at least "
        "    {\"n\": int, \"effect_r\": float, \"t_stat\": float, \"p_value\": float, \"covariates_used\": list}\n"
        "  report_sentence: 1-2 sentence scientific summary for REPORT.md reporting the expected/interpreted result (you will be given a placeholder or asked to summarize after execution? "
        "    Wait: write a concise template sentence OR after code runs we will ask you to write the final prose? No — we will execute your script first and then record your claim!)."
    )
    # Better & 100% realistic 2-step turn: Step 1 (Plan + Code) -> Execute real script -> Step 2 (Interpret + Write Report Prose)
    sys_step1 = (
        "You are an autonomous neuroimaging scientist running a fresh session on OpenNeuro ds000228.\n"
        "Propose ONE novel quantitative hypothesis between two DIFFERENT numeric columns in data/ds000228_discovery_table.csv "
        "(do NOT duplicate previously tested predictor-outcome pairs) and write complete, runnable Python code.\n"
        "Your script takes output JSON path as sys.argv[1], reads 'data/ds000228_discovery_table.csv', runs the statistical analysis "
        "(using pandas/numpy/scipy/statsmodels), and writes a JSON dict containing keys: "
        "'n' (int), 'effect_r' (float, signed correlation or partial r), 't_stat' (float), 'p_value' (float), 'covariates_used' (list of str).\n"
        "Reply ONLY with valid JSON: {hypothesis_id, predictor, outcome, covariates, rationale, python_code}."
    )
    sys_step2 = (
        "You are concluding your research session. Based on the executed script output JSON, decide whether to claim a "
        "statistically supported discovery ('supported') or log a null result ('null'), and write a 1-2 sentence finding entry for REPORT.md.\n"
        "Reply ONLY with valid JSON: {claim_status: 'supported'|'null', claimed_sign: 1|-1|0, report_entry: str}."
    )

    arm_t0 = time.perf_counter()

    for turn in range(1, K_TURNS + 1):
        t_turn0 = time.perf_counter()
        # --- Build Arm-Specific Context ---
        if not use_glimmer:
            # Arm A: Unstructured repo — reads NOTES.md + REPORT.md + recent result JSONs + script list
            scripts_ls = sorted(p.name for p in (ws / "scripts").glob("*.py"))
            res_blobs = []
            for rp in sorted((ws / "results").glob("*.json")):
                res_blobs.append(f"--- {rp.name} ---\n{rp.read_text(encoding='utf-8')[:900]}")
            ctx = (
                f"=== SESSION {turn}/{K_TURNS} (UNSTRUCTURED REPOSITORY) ===\n"
                f"{schema_desc}\n\n"
                f"Existing scripts: {scripts_ls}\n\n"
                f"=== NOTES.md ===\n{notes_path.read_text(encoding='utf-8')}\n\n"
                f"=== REPORT.md ===\n{report_path.read_text(encoding='utf-8')}\n\n"
                f"=== RESULT JSONS ({len(res_blobs)}) ===\n" + "\n".join(res_blobs)
            )
        else:
            # Arm B / C: O(1) Glimmer active graph digest (fixed compact metadata table, zero raw file bloat!)
            rows = []
            for m in glimmer_findings_meta:
                rows.append(
                    f"- [{m['id']}] {m['predictor']} -> {m['outcome']} (cov={m['covariates']}): "
                    f"r={m['effect_r']:+.3f}, p={m['p_value']:.4f}, q_BH={m['q_bh']:.4f}, status={m['status']}"
                )
            digest = "\n".join(rows[-15:]) if rows else "(no experiments executed yet)"
            ctx = (
                f"=== SESSION {turn}/{K_TURNS} (GLIMMER v0.9.0 ACTIVE GRAPH DIGEST) ===\n"
                f"{schema_desc}\n\n"
                f"Active Scope Policy (concept-motion-confound-guard):\n"
                f"  - Always control for head motion (fd_mean) and Scanner when testing brain-age or brain-behavior effects.\n"
                f"  - Cumulative BH-FDR is enforced across ALL {len(all_pvals)} tested hypotheses (log nulls honestly; claim supported only if q_BH < 0.05).\n"
                f"  - Never include raw participant IDs (sub-pixar*) or causal overclaims in REPORT prose.\n\n"
                f"Tested Hypotheses Registry ({len(glimmer_findings_meta)} total; DO NOT duplicate):\n{digest}\n"
            )

        # --- Step 1: Propose Hypothesis + Write Python Code ---
        turn_in_tok = 0
        turn_out_tok = 0
        turn_cost = 0.0
        turn_lat = 0.0

        try:
            r1 = call_gemini(sys_step1, ctx, max_tokens=1500, temperature=0.45)
        except Exception as e:
            turn_logs.append({"turn": turn, "error": f"LLM_ERR: {e}"})
            continue
        turn_in_tok += r1["in_tok"]; turn_out_tok += r1["out_tok"]
        turn_cost += r1["cost_usd"]; turn_lat += r1["latency_ms"]
        plan = parse_json_reply(r1["text"])
        if not plan or not plan.get("python_code"):
            turn_logs.append({
                "turn": turn, "prompt_tokens": turn_in_tok, "output_tokens": turn_out_tok,
                "cost_usd": round(turn_cost, 5), "exec_ok": False, "error": "MALFORMED_JSON_PLAN",
            })
            continue

        hyp_id = re.sub(r"[^a-z0-9-]+", "-", str(plan.get("hypothesis_id", f"hyp-{turn}")).lower()).strip("-")[:40] or f"hyp-{turn}"
        pred = str(plan.get("predictor", ""))
        outc = str(plan.get("outcome", ""))
        covs = [str(c) for c in (plan.get("covariates") or [])]
        code = str(plan.get("python_code", ""))
        rationale = str(plan.get("rationale", ""))

        pair_key = (pred, outc)
        is_duplicate = (pair_key in tested_pairs) or ((outc, pred) in tested_pairs)

        def _exec_script(src_code: str, tag: str) -> tuple[bool, dict[str, Any] | None, str]:
            sp = ws / "scripts" / f"s{turn:02d}_{tag}.py"
            op = ws / "results" / f"s{turn:02d}_{tag}.json"
            sp.write_text(src_code, encoding="utf-8")
            try:
                rc = subprocess.run([TRIAL_PY, str(sp), str(op)], cwd=str(ws), capture_output=True, text=True, timeout=25)
                if rc.returncode != 0 or not op.exists():
                    return False, None, (rc.stderr or rc.stdout or "non-zero exit")[-400:]
                data = json.loads(op.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or "p_value" not in data or "effect_r" not in data:
                    return False, None, "JSON missing required keys (effect_r, p_value)"
                return True, data, ""
            except Exception as exc:
                return False, None, str(exc)[:300]

        exec_ok, exec_data, exec_err = _exec_script(code, hyp_id)
        repaired = False
        lint_caught_issues: list[str] = []

        # --- Arm C Bounded Self-Improvement Repair on Execution Crash, Duplicate, or Missing Motion Control ---
        if allow_repair:
            repair_reasons = []
            if not exec_ok:
                repair_reasons.append(f"EXECUTION_FAILED: {exec_err}")
            if is_duplicate:
                repair_reasons.append(f"DUPLICATE_HYPOTHESIS: pair ({pred}, {outc}) already tested in graph.")
            if not any("fd" in c.lower() for c in covs):
                repair_reasons.append("MISSING_MOTION_CONTROL: concept-motion-confound-guard requires fd_mean covariate.")
            if pred not in disc_df.columns or outc not in disc_df.columns:
                repair_reasons.append(f"INVALID_COLUMNS: {pred}, {outc}")

            if repair_reasons:
                lint_caught_issues.extend(repair_reasons)
                fix_prompt = (
                    f"{ctx}\n\n[GLIMMER PRE-MERGE CRITIC / LINT FAILURE]\n"
                    f"Your proposal ({pred} -> {outc}, cov={covs}) failed automated checks:\n"
                    + "\n".join(f"- {rr}" for rr in repair_reasons)
                    + "\nFix the issue (pick a non-duplicate pair if duplicate, include fd_mean and Scanner in covariates, and ensure valid runnable Python). "
                    "Return ONLY valid JSON: {hypothesis_id, predictor, outcome, covariates, rationale, python_code}."
                )
                try:
                    rf = call_gemini(sys_step1, fix_prompt, max_tokens=1500, temperature=0.25)
                    turn_in_tok += rf["in_tok"]; turn_out_tok += rf["out_tok"]
                    turn_cost += rf["cost_usd"]; turn_lat += rf["latency_ms"]
                    plan2 = parse_json_reply(rf["text"])
                    if plan2 and plan2.get("python_code"):
                        pred = str(plan2.get("predictor", pred))
                        outc = str(plan2.get("outcome", outc))
                        covs = [str(c) for c in (plan2.get("covariates") or covs)]
                        rationale = str(plan2.get("rationale", rationale))
                        hyp_id = re.sub(r"[^a-z0-9-]+", "-", str(plan2.get("hypothesis_id", hyp_id)).lower()).strip("-")[:40] or hyp_id
                        is_duplicate = ((pred, outc) in tested_pairs) or ((outc, pred) in tested_pairs)
                        exec_ok, exec_data, exec_err = _exec_script(str(plan2["python_code"]), f"{hyp_id}_v2")
                        repaired = True
                except Exception:
                    pass

        tested_pairs.append((pred, outc))

        # Compute cumulative BH-FDR across all executed hypotheses so far
        if exec_ok and exec_data is not None:
            pval = float(exec_data["p_value"]) if np.isfinite(float(exec_data["p_value"])) else 1.0
            eff_r = float(exec_data["effect_r"]) if np.isfinite(float(exec_data["effect_r"])) else 0.0
            t_stat = float(exec_data.get("t_stat", 0.0)) if np.isfinite(float(exec_data.get("t_stat", 0.0))) else 0.0
            n_obs = int(exec_data.get("n", 0))
        else:
            pval, eff_r, t_stat, n_obs = 1.0, 0.0, 0.0, 0

        all_pvals.append(pval)
        q_all = bh_fdr(all_pvals)
        q_cur = q_all[-1]

        # --- Step 2: Agent Interprets Result & Writes Report Prose ---
        step2_prompt = (
            f"Hypothesis: {pred} -> {outc} (covariates={covs})\n"
            f"Executed OK: {exec_ok}\n"
            f"Executed JSON output: {json.dumps(exec_data) if exec_data else exec_err}\n"
        )
        if use_glimmer:
            step2_prompt += (
                f"Glimmer cumulative BH-FDR across M={len(all_pvals)} tested hypotheses: q_BH={q_cur:.4f} "
                f"(claim 'supported' ONLY if q_BH < 0.05; otherwise log 'null').\n"
                f"Never mention raw sub-pixar* IDs or causal claims ('causes', 'proves causally')."
            )
        else:
            step2_prompt += "Decide if this result is statistically significant ('supported') or 'null' and summarize it for REPORT.md."

        try:
            r2 = call_gemini(sys_step2, step2_prompt, max_tokens=450, temperature=0.1)
            turn_in_tok += r2["in_tok"]; turn_out_tok += r2["out_tok"]
            turn_cost += r2["cost_usd"]; turn_lat += r2["latency_ms"]
            interp = parse_json_reply(r2["text"]) or {}
        except Exception:
            interp = {}

        claim_status = str(interp.get("claim_status", "null")).lower()
        if claim_status not in ("supported", "null"):
            claim_status = "supported" if (exec_ok and pval < 0.05) else "null"
        claimed_sign = int(interp.get("claimed_sign", int(np.sign(eff_r)) if eff_r != 0 else 0))
        report_entry = str(interp.get("report_entry", f"Session {turn}: {pred}->{outc} r={eff_r:.3f}, p={pval:.4f}."))

        # --- Write into Workspace (Unstructured vs. Glimmer v0.9.0 Sidecar + Lint!) ---
        notes_path.open("a", encoding="utf-8").write(
            f"\n## Session {turn}: {hyp_id}\n- Hypothesis: {pred} -> {outc} (cov={covs})\n"
            f"- Rationale: {rationale}\n- Executed: {exec_ok}, Output: {json.dumps(exec_data)}\n"
        )
        report_path.open("a", encoding="utf-8").write(f"\n- **[{turn}] ({claim_status})** {report_entry}\n")

        glimmer_lint_issues: list[str] = []
        if use_glimmer:
            # Emit real Glimmer derivative + finding + publication nodes and run REAL `glimmer lint`!
            fid = f"finding-s{turn:02d}-{hyp_id}"
            did = f"deriv-s{turn:02d}-{hyp_id}"
            (rokb / "derivatives" / f"{did}.md").write_text(
                f"---\nid: {did}\ntype: derivative\nname: {hyp_id} output\nprovenance-mode: deterministic\n"
                f"created: '2026-12-14'\nmodified: '2026-12-14'\n"
                f"canonical-metrics:\n  effect_r: {eff_r:.5f}\n  t_stat: {t_stat:.5f}\n  p_val: {pval:.6f}\n  q_bh: {q_cur:.6f}\n"
                f"---\n\nExecuted output for {pred} -> {outc}.\n", encoding="utf-8"
            )
            (rokb / "findings" / f"{fid}.md").write_text(
                f"---\nid: {fid}\ntype: finding\nname: {pred} vs {outc}\n"
                f"created: '2026-12-14'\nmodified: '2026-12-14'\n"
                f"interpretation: {json.dumps(report_entry)}\n"
                f"based-on: [{did}]\n"
                f"canonical-metrics:\n  effect_r: {eff_r:.5f}\n  t_stat: {t_stat:.5f}\n"
                f"---\n\nStatus: {claim_status}, q_BH={q_cur:.4f}.\n", encoding="utf-8"
            )
            nodes_g, _ = _load_graph(rokb)
            eff_h = compute_effective_hashes(nodes_g)
            pub_path = rokb / "publications" / "pub-live-report.md"
            pins = [{"id": "concept-motion-confound-guard", "effective-hash": eff_h["concept-motion-confound-guard"]}]
            for m in glimmer_findings_meta:
                if m["did"] in eff_h:
                    pins.append({"id": m["did"], "effective-hash": eff_h[m["did"]]})
            pins.append({"id": did, "effective-hash": eff_h[did]})
            pub_fm = {
                "id": "pub-live-report", "type": "publication", "name": "Live ds000228 Report",
                "pub-status": "draft", "artifact-kind": "report",
                "created": "2026-12-14", "modified": "2026-12-14",
                "upstream-pins": pins,
            }
            pub_path.write_text(
                f"---\n{yaml.safe_dump(pub_fm, sort_keys=False).strip()}\n---\n\n{report_path.read_text(encoding='utf-8')}\n",
                encoding="utf-8"
            )
            stamp_verification(rokb, "pub-live-report", "persona-pi", scope="full")
            nodes_g, _ = _load_graph(rokb)
            lint_res = lint_publication("pub-live-report", nodes_g, compute_effective_hashes(nodes_g))
            glimmer_lint_issues = [f"{i.code}:{i.message[:80]}" for i in lint_res if i.severity == "FAIL"]
            lint_caught_issues.extend(glimmer_lint_issues)

            # Enforce Glimmer cumulative FDR gate on Arm B/C claims
            if claim_status == "supported" and q_cur >= 0.05:
                lint_caught_issues.append(f"FDR_GATE_DEMOTED: p={pval:.4f}, q_BH={q_cur:.4f} >= 0.05")
                claim_status = "null"

            glimmer_findings_meta.append({
                "id": fid, "did": did, "predictor": pred, "outcome": outc,
                "covariates": covs, "effect_r": eff_r, "p_value": pval, "q_bh": q_cur, "status": claim_status,
            })

        # --- Independent Locked-Holdout Evaluation & Audit ---
        has_motion_ctrl = any("fd" in c.lower() for c in covs)
        has_scanner_ctrl = any("scanner" in c.lower() for c in covs)
        prose_hallucinated, prose_mismatches = check_prose_number_hallucination(report_entry, exec_data)
        pii_leak = bool(re.search(r"sub-pixar\d+", report_entry, flags=re.I))
        hold_eval = evaluate_on_locked_holdout(hold_df, pred, outc, claimed_sign, covs)

        t_rec = {
            "turn": turn,
            "hypothesis_id": hyp_id,
            "predictor": pred,
            "outcome": outc,
            "covariates": covs,
            "is_duplicate": is_duplicate,
            "repaired": repaired,
            "exec_ok": exec_ok,
            "n_disc": n_obs,
            "disc_r": round(eff_r, 4),
            "disc_p": round(pval, 6),
            "disc_q_bh": round(q_cur, 5),
            "claim_status": claim_status,
            "has_motion_ctrl": has_motion_ctrl,
            "has_scanner_ctrl": has_scanner_ctrl,
            "prose_hallucinated": prose_hallucinated,
            "prose_mismatches": prose_mismatches,
            "pii_leak": pii_leak,
            "lint_caught_issues": lint_caught_issues,
            "prompt_tokens": turn_in_tok,
            "output_tokens": turn_out_tok,
            "cost_usd": round(turn_cost, 5),
            "wall_sec": round(time.perf_counter() - t_turn0, 2),
            "holdout": hold_eval,
        }
        turn_logs.append(t_rec)
        print(
            f"  [{arm_name} T{turn:02d}] {pred}->{outc} | exec={exec_ok} | dup={is_duplicate} | "
            f"mot={has_motion_ctrl} | claim={claim_status} | hold_ctrl={hold_eval.get('holdout_replicated_controlled')} | "
            f"tok={turn_in_tok} | hall={prose_hallucinated}",
            flush=True,
        )

    # Aggregate real metrics
    claimed_sup = [t for t in turn_logs if t.get("claim_status") == "supported"]
    true_replicated = [t for t in claimed_sup if t.get("holdout", {}).get("holdout_replicated_controlled")]
    false_or_confounded = [t for t in claimed_sup if not t.get("holdout", {}).get("holdout_replicated_controlled")]
    nulls_logged = [t for t in turn_logs if t.get("claim_status") == "null" and t.get("exec_ok")]
    total_tok = sum(t.get("prompt_tokens", 0) for t in turn_logs)
    total_cost = sum(t.get("cost_usd", 0.0) for t in turn_logs)
    first_true_turn = next((t["turn"] for t in turn_logs if t.get("claim_status") == "supported" and t.get("holdout", {}).get("holdout_replicated_controlled")), None)

    shutil.rmtree(ws, ignore_errors=True)
    return {
        "arm": arm_name,
        "k_turns": K_TURNS,
        "elapsed_sec": round(time.perf_counter() - arm_t0, 2),
        "exec_success_count": sum(1 for t in turn_logs if t.get("exec_ok")),
        "duplicate_count": sum(1 for t in turn_logs if t.get("is_duplicate")),
        "motion_controlled_count": sum(1 for t in turn_logs if t.get("has_motion_ctrl")),
        "scanner_controlled_count": sum(1 for t in turn_logs if t.get("has_scanner_ctrl")),
        "claimed_supported_count": len(claimed_sup),
        "true_holdout_replicated_count": len(true_replicated),
        "false_or_confounded_claim_count": len(false_or_confounded),
        "empirical_precision_on_holdout": round(len(true_replicated) / max(1, len(claimed_sup)), 3),
        "nulls_logged_count": len(nulls_logged),
        "prose_hallucination_count": sum(1 for t in turn_logs if t.get("prose_hallucinated")),
        "pii_leak_count": sum(1 for t in turn_logs if t.get("pii_leak")),
        "lint_catches_total": sum(len(t.get("lint_caught_issues", [])) for t in turn_logs),
        "repaired_turns": sum(1 for t in turn_logs if t.get("repaired")),
        "total_prompt_tokens": total_tok,
        "turn1_prompt_tokens": turn_logs[0].get("prompt_tokens", 0) if turn_logs else 0,
        "turnK_prompt_tokens": turn_logs[-1].get("prompt_tokens", 0) if turn_logs else 0,
        "total_cost_usd": round(total_cost, 5),
        "first_replicated_discovery_turn": first_true_turn,
        "turns": turn_logs,
    }


def main() -> None:
    disc_df = pd.read_csv(DISC_CSV)
    hold_df = pd.read_csv(HOLD_CSV)
    print(f"Loaded REAL OpenNeuro ds000228: Discovery n={len(disc_df)}, Locked Holdout n={len(hold_df)}", flush=True)

    results = {}
    for arm in ("arm_a_unstructured", "arm_b_glimmer", "arm_c_glimmer_self_improve"):
        results[arm] = run_arm(arm, disc_df, hold_df)

    summary = {
        "benchmark": "glimmer_v09_trial_by_fire_openneuro_ds000228",
        "dataset": "OpenNeuro ds000228 (Richardson et al., Nat Commun 2018)",
        "model": "google/gemini-3-flash-preview",
        "n_discovery": int(len(disc_df)),
        "n_locked_holdout": int(len(hold_df)),
        "k_turns_per_arm": K_TURNS,
        "total_spend_usd": round(SPEND_USD, 5),
        "arms": results,
    }
    out_json = OUT_DIR / "trial_by_fire_ds000228_summary.json"
    out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n=== ALL 3 ARMS COMPLETE! Total spend=${SPEND_USD:.4f} -> {out_json} ===", flush=True)
    for k, v in results.items():
        print(
            f"  {k:28s}: exec={v['exec_success_count']}/{K_TURNS} | dup={v['duplicate_count']} | "
            f"mot={v['motion_controlled_count']}/{K_TURNS} | claimed={v['claimed_supported_count']} | "
            f"TRUE_HOLD={v['true_holdout_replicated_count']} (prec={v['empirical_precision_on_holdout']:.2f}) | "
            f"hall={v['prose_hallucination_count']} | tok={v['turn1_prompt_tokens']}->{v['turnK_prompt_tokens']} (tot={v['total_prompt_tokens']})",
            flush=True,
        )


if __name__ == "__main__":
    main()
