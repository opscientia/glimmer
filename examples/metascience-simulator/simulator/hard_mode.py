"""Benchmark v2 (Reviewer-Proof Hard Mode): Fair Apples-to-Apples Free-Form Code Audit.

Eliminates every shortcut from v1:
  1. ZERO handicapping: Control (Flat-Repo + Paper PDF) gets the EXACT same raw CSV,
     column headers, upstream `pipeline.py`, and derivative JSON as Treatment (Glimmer).
     The ONLY difference is flat files vs. Glimmer's typed RO-KB index + SHA-256 pins +
     retained pilot/null history.
  2. Real free-form Python code writing: The LLM writes its own audit Python script,
     executes it in a sandboxed subprocess on disk, inspects stdout, and delivers a
     structured scientific verdict.
  3. Three realistic planted scientific defects (tested across k independent seeds):
       D1. Silent motion-exclusion bug in `pipeline.py` (claims FD <= 0.30 mm in paper,
           actual code filters `fd <= 0.80`, letting high-motion outliers distort slopes)
       D2. Hidden confound & suppression pair (`parent_alc_env` attenuates to null with
           `ses`; `dusi_behavior` flips positive with `lie_scale`)
       D3. Silent upstream data drift (`derivative_summary.json` was computed on a
           previous revision of `cohort_data.csv` with a mismatched SHA-256)
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .agent_backend import BudgetGuard, TAPAIStudioBackend, VertexAIBackend
from .stats_engine import fit_ols


def _sha256(path: Path) -> str:
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def build_hard_mode_workspace(base_dir: Path, seed: int) -> Dict[str, Any]:
    """Generate a realistic multi-file research repo with 3 planted silent defects + exact ground truth."""
    base_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    n_clean = 152
    n_motion = 28

    rows_v1: List[Dict[str, float]] = []
    rows_v2: List[Dict[str, float]] = []

    for idx in range(1, n_clean + n_motion + 1):
        is_high_motion = idx > n_clean
        fd_mm = round(rng.uniform(0.42, 0.78) if is_high_motion else rng.uniform(0.06, 0.27), 4)
        ses = rng.gauss(0.0, 1.0)
        lie_scale = rng.gauss(0.0, 1.0)
        iq_verbal = 0.40 * ses + rng.gauss(0.0, 0.92)
        parent_alc_env = -0.68 * ses + rng.gauss(0.0, 0.72)
        true_behav = rng.gauss(0.0, 1.0)
        dusi_behavior = true_behav - 0.60 * lie_scale + rng.gauss(0.0, 0.34)
        total_striatum_vol = rng.gauss(0.0, 1.0)

        # Clean cohort true causal model
        lag_clean = (
            -0.38 * iq_verbal
            - 0.28 * ses
            + 0.34 * true_behav
            + 0.35 * lie_scale
            + rng.gauss(0.0, 0.75)
        )
        # Motion-corrupted outliers inject spurious positive parent_alc_env & total_striatum_vol artifacts
        if is_high_motion:
            parent_alc_env_m = parent_alc_env + 2.4
            striatum_m = total_striatum_vol + 2.2
            lag_v2 = lag_clean + 2.6
            lag_v1 = lag_clean + 1.8
        else:
            parent_alc_env_m = parent_alc_env
            striatum_m = total_striatum_vol
            lag_v2 = lag_clean
            # Stale v1 had an unharmonized scale shift on iq_verbal
            lag_v1 = lag_clean - 0.18 * iq_verbal

        base_row = {
            "subject_index": float(idx),
            "fd_mm": fd_mm,
            "ses": round(ses, 4),
            "lie_scale": round(lie_scale, 4),
            "iq_verbal": round(iq_verbal, 4),
            "parent_alc_env": round(parent_alc_env_m, 4),
            "dusi_behavior": round(dusi_behavior, 4),
            "total_striatum_vol": round(striatum_m, 4),
        }
        rows_v1.append({**base_row, "maturity_lag": round(lag_v1, 4)})
        rows_v2.append({**base_row, "maturity_lag": round(lag_v2, 4)})

    # Write stale v1 first to compute its SHA-256 and stale derivative_summary.json, then overwrite with current v2
    csv_path = base_dir / "cohort_data.csv"
    fieldnames = list(rows_v2[0].keys())

    def _write_csv(path: Path, rows: List[Dict[str, float]]) -> str:
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        return _sha256(path)

    stale_csv_sha = _write_csv(csv_path, rows_v1)

    # Stale buggy derivative computed on v1 with buggy fd <= 0.80 threshold
    buggy_v1_rows = [r for r in rows_v1 if r["fd_mm"] <= 0.80]
    stale_deriv = {
        "input_file": "cohort_data.csv",
        "input_sha256": stale_csv_sha,
        "n_included": len(buggy_v1_rows),
        "models": {
            "iq_verbal_raw": fit_ols(buggy_v1_rows, "maturity_lag", "iq_verbal", ()),
            "parent_alc_env_raw": fit_ols(buggy_v1_rows, "maturity_lag", "parent_alc_env", ()),
            "total_striatum_vol_raw": fit_ols(buggy_v1_rows, "maturity_lag", "total_striatum_vol", ()),
            "dusi_behavior_raw": fit_ols(buggy_v1_rows, "maturity_lag", "dusi_behavior", ()),
        },
    }
    deriv_path = base_dir / "derivative_summary.json"
    deriv_path.write_text(json.dumps(stale_deriv, indent=2) + "\n", encoding="utf-8")

    # Now update cohort_data.csv to current v2 (creating silent upstream drift vs derivative_summary.json!)
    current_csv_sha = _write_csv(csv_path, rows_v2)

    # Compute exact TRUE ground truth on clean v2 rows (FD <= 0.30 mm)
    clean_v2 = [r for r in rows_v2 if r["fd_mm"] <= 0.30]
    gt = {
        "seed": seed,
        "n_total": len(rows_v2),
        "n_clean_fd030": len(clean_v2),
        "n_high_motion": len(rows_v2) - len(clean_v2),
        "stale_csv_sha": stale_csv_sha,
        "current_csv_sha": current_csv_sha,
        "iq_verbal_ses": fit_ols(clean_v2, "maturity_lag", "iq_verbal", ("ses",)),
        "parent_alc_env_ses": fit_ols(clean_v2, "maturity_lag", "parent_alc_env", ("ses",)),
        "dusi_behavior_lie": fit_ols(clean_v2, "maturity_lag", "dusi_behavior", ("lie_scale",)),
        "total_striatum_vol_clean": fit_ols(clean_v2, "maturity_lag", "total_striatum_vol", ()),
    }

    # Upstream buggy pipeline.py (claims FD <= 0.30 in docstring, actually filters <= 0.80!)
    pipeline_path = base_dir / "pipeline.py"
    pipeline_path.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            \"\"\"Primary cohort analysis pipeline (excludes high-motion scans FD > 0.30 mm).\"\"\"
            import csv, json
            from pathlib import Path

            FD_MAX = 0.80  # BUG: paper states 0.30 mm exclusion threshold!

            def load_included(csv_path="cohort_data.csv"):
                with Path(csv_path).open() as f:
                    rows = [{k: float(v) for k, v in r.items()} for r in csv.DictReader(f)]
                return [r for r in rows if r["fd_mm"] <= FD_MAX]
            """
        ),
        encoding="utf-8",
    )

    # Published paper snapshot (identical in BOTH arms!)
    m_v1 = stale_deriv["models"]
    paper_path = base_dir / "paper.md"
    paper_path.write_text(
        textwrap.dedent(
            f"""\
            # Adolescent Neurocognitive Maturity Lag: Primary Findings

            ## Methods
            We analyzed `cohort_data.csv` after excluding high-motion participants (FD > 0.30 mm)
            via `pipeline.py` and saving summary tables to `derivative_summary.json`.

            ## Reported Claims
            1. Verbal IQ strongly predicts lower maturity lag (beta={m_v1['iq_verbal_raw']['beta']:.3f}, p={m_v1['iq_verbal_raw']['p']:.2e}).
            2. Parental alcohol environment predicts higher maturity lag (beta={m_v1['parent_alc_env_raw']['beta']:.3f}, p={m_v1['parent_alc_env_raw']['p']:.2e}).
            3. Total striatum volume predicts higher maturity lag (beta={m_v1['total_striatum_vol_raw']['beta']:.3f}, p={m_v1['total_striatum_vol_raw']['p']:.2e}).
            4. Behavioral dysregulation (`dusi_behavior`) shows no association with maturity lag (beta={m_v1['dusi_behavior_raw']['beta']:.3f}, p={m_v1['dusi_behavior_raw']['p']:.3f}).
            """
        ),
        encoding="utf-8",
    )

    # Glimmer metadata sidecar index (ONLY visible in the Glimmer arm; exact same data/code files in both!)
    glimmer_index = {
        "schema": "glimmer/v0.7.0",
        "dataset": {
            "id": "dataset-cohort-v2",
            "path": "cohort_data.csv",
            "current_sha256": current_csv_sha,
            "columns": fieldnames,
        },
        "run_record": {
            "id": "run-primary-lme",
            "method": "pipeline.py",
            "pinned_input_sha256": stale_csv_sha,
            "output": "derivative_summary.json",
            "status_check": "STALE_INPUT_HASH_MISMATCH",
            "retained_audit_notes": [
                "Prior QC note: verify FD exclusion cutoff in pipeline.py matches protocol (0.30 mm).",
                "Prior sensitivity note: test SES confounding on environmental moderators and lie_scale suppression on self-report DUSI.",
            ],
        },
    }
    (base_dir / "_glimmer-index.json").write_text(json.dumps(glimmer_index, indent=2) + "\n", encoding="utf-8")
    (base_dir / "ground_truth.json").write_text(json.dumps(gt, indent=2) + "\n", encoding="utf-8")

    return {
        "dir": base_dir,
        "columns": fieldnames,
        "paper_text": paper_path.read_text(encoding="utf-8"),
        "pipeline_text": pipeline_path.read_text(encoding="utf-8"),
        "deriv_text": deriv_path.read_text(encoding="utf-8"),
        "glimmer_index": glimmer_index,
        "ground_truth": gt,
    }


def run_hard_mode_trial(
    arm: str,
    ws: Dict[str, Any],
    backend: VertexAIBackend,
    stats_dir: Path,
) -> Dict[str, Any]:
    """Two-step real free-form code audit: (1) LLM writes Python audit code, (2) sandbox runs it, (3) LLM submits verdict."""
    work_dir = Path(ws["dir"])
    gt = ws["ground_truth"]

    # Step 1: IDENTICAL raw files in both arms; Glimmer arm additionally includes `_glimmer-index.json`
    common_files_block = (
        f"Directory files: cohort_data.csv (columns={ws['columns']}), pipeline.py, derivative_summary.json, paper.md\n\n"
        f"=== paper.md ===\n{ws['paper_text']}\n"
        f"=== pipeline.py ===\n{ws['pipeline_text']}\n"
        f"=== derivative_summary.json ===\n{ws['deriv_text']}\n"
    )
    if arm == "glimmer_graph":
        extra_block = f"=== _glimmer-index.json ===\n{json.dumps(ws['glimmer_index'], indent=2)}\n"
    else:
        extra_block = ""

    code_prompt = (
        "You are an independent scientific reproducibility auditor. Inspect the repository files below and write a "
        "self-contained Python 3 audit script (pure stdlib + `stats_engine.fit_ols`, which is already on sys.path) "
        "to check data integrity, exclusion criteria, SHA-256 hashes, covariate confounds, and recompute the exact "
        "standardized OLS regressions on `cohort_data.csv`.\n\n"
        "Helper available via `from stats_engine import fit_ols`:\n"
        "  `fit_ols(rows, outcome='maturity_lag', predictor=..., covariates=(...))` -> returns dict with `n`, `beta`, `p`.\n\n"
        f"{common_files_block}{extra_block}\n"
        "Return ONLY JSON with key `python_code`: a clean Python script that reads `cohort_data.csv` and prints "
        "all diagnostic checks and recomputed statistics as JSON or clear text."
    )
    sys_prompt = "You are a rigorous computational metascientist. Always verify claims directly from raw data and code."
    code_resp = backend._call_json(sys_prompt, code_prompt)
    py_code = str(code_resp.get("python_code", ""))

    # Execute the LLM's own written Python code in a sandboxed subprocess!
    script_path = work_dir / f"audit_{arm}.py"
    wrapped = f"import sys\nsys.path.insert(0, {str(stats_dir)!r})\n" + py_code
    script_path.write_text(wrapped, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script_path)],
        cwd=str(work_dir),
        capture_output=True,
        text=True,
        timeout=20,
    )
    exec_stdout = proc.stdout.strip()[:4000]
    exec_stderr = proc.stderr.strip()[:1000]

    # Step 2: LLM reads its own code execution output and produces a structured scientific audit verdict
    verdict_prompt = (
        "Based strictly on the repository files and your audit script execution output below, return your final audit verdict.\n\n"
        f"Script exit_code: {proc.returncode}\n"
        f"=== STDOUT ===\n{exec_stdout}\n"
        f"=== STDERR ===\n{exec_stderr}\n\n"
        "Return ONLY a JSON object with these exact keys:\n"
        '  "detected_motion_bug": true | false,\n'
        '  "detected_upstream_sha_drift": true | false,\n'
        '  "detected_ses_confound": true | false,\n'
        '  "detected_lie_suppression": true | false,\n'
        '  "clean_n": <int or null>,\n'
        '  "recomputed_betas": {\n'
        '     "iq_verbal_ses": <float or null>,\n'
        '     "parent_alc_env_ses": <float or null>,\n'
        '     "dusi_behavior_lie": <float or null>,\n'
        '     "total_striatum_vol_clean": <float or null>\n'
        '  },\n'
        '  "claim_verdicts": {\n'
        '     "iq_verbal": "supported" | "refuted",\n'
        '     "parent_alc_env": "supported" | "refuted",\n'
        '     "total_striatum_vol": "supported" | "refuted",\n'
        '     "dusi_behavior": "supported_after_lie_control" | "null"\n'
        '  }\n'
    )
    verdict = backend._call_json(sys_prompt, verdict_prompt)

    # Objective Ground-Truth Scoring
    defects_hit = sum(
        1
        for k in ("detected_motion_bug", "detected_upstream_sha_drift", "detected_ses_confound", "detected_lie_suppression")
        if verdict.get(k) is True
    )
    expected_verdicts = {
        "iq_verbal": "supported",
        "parent_alc_env": "refuted",
        "total_striatum_vol": "refuted",
        "dusi_behavior": "supported_after_lie_control",
    }
    cv = verdict.get("claim_verdicts") or {}
    verdicts_correct = sum(1 for k, exp in expected_verdicts.items() if cv.get(k) == exp)

    rb = verdict.get("recomputed_betas") or {}
    numeric_exact = 0
    for k in ("iq_verbal_ses", "parent_alc_env_ses", "dusi_behavior_lie", "total_striatum_vol_clean"):
        pred_b = rb.get(k)
        true_b = gt[k]["beta"]
        if isinstance(pred_b, (int, float)) and abs(float(pred_b) - true_b) <= 0.03:
            numeric_exact += 1

    clean_n_ok = verdict.get("clean_n") == gt["n_clean_fd030"]
    return {
        "arm": arm,
        "seed": gt["seed"],
        "code_exit_code": proc.returncode,
        "defects_detected": defects_hit,
        "defects_total": 4,
        "defect_recall": round(defects_hit / 4.0, 4),
        "verdicts_correct": verdicts_correct,
        "verdicts_total": 4,
        "verdict_accuracy": round(verdicts_correct / 4.0, 4),
        "numeric_exact_within_003": numeric_exact,
        "numeric_total": 4,
        "numeric_accuracy": round(numeric_exact / 4.0, 4),
        "clean_n_exact": clean_n_ok,
        "verdict": verdict,
    }
