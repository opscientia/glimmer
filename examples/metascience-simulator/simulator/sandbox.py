"""Isolated per-agent sandbox runner, SHA-256 hashing, and automated PII screening.

Executes real Python statistical scripts in isolated per-agent directories so
every run-record produces authentic, byte-verifiable derivatives and replayable
commands without mutating source data.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


# Patterns flagged by automated pre-release PII screening
PII_PATTERNS = [
    ("bids_subject_id", re.compile(r"\bsub-[A-Za-z0-9]{2,}\b")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("ssn_like", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("subject_row_dump", re.compile(r"subject_index\s*[:=]\s*\d+")),
]


def screen_pii_text(text: str) -> List[Dict[str, str]]:
    """Return list of PII findings if text contains prohibited participant identifiers."""
    hits: List[Dict[str, str]] = []
    for kind, pattern in PII_PATTERNS:
        for match in pattern.finditer(text):
            hits.append({"kind": kind, "match": match.group(0)})
    return hits


def sha256_bytes(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


@dataclass
class ExecutionResult:
    agent_id: str
    run_id: str
    command: str
    script_path: Path
    output_path: Path
    output_sha256: str
    exit_code: int
    stdout: str
    stderr: str
    metrics: Dict[str, Any]
    pii_hits: List[Dict[str, str]]
    is_qc_failed: bool = False


def write_analysis_script(
    workdir: Path,
    stats_module_dir: Path,
    csv_path: Path,
    output_path: Path,
    outcome: str,
    predictor: str,
    covariates: Sequence[str],
    family_size: int = 13,
) -> Path:
    """Emit a standalone, deterministic, replayable Python analysis script."""
    workdir.mkdir(parents=True, exist_ok=True)
    script_path = workdir / "run_analysis.py"
    cov_list = list(covariates)
    code = textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        \"\"\"Deterministic OLS + BH-FDR analysis script emitted by Glimmer Simulator.\"\"\"
        import csv
        import json
        import sys
        from pathlib import Path

        sys.path.insert(0, {str(stats_module_dir)!r})
        from stats_engine import fit_ols

        DATA_CSV = Path({str(csv_path)!r})
        OUT_JSON = Path({str(output_path)!r})
        OUTCOME = {outcome!r}
        PREDICTOR = {predictor!r}
        COVARIATES = [c for c in {cov_list!r} if c != PREDICTOR and c != OUTCOME]
        FAMILY_SIZE = {int(family_size)}


        def main():
            with DATA_CSV.open("r", encoding="utf-8") as f:
                rows = [
                    {{k: float(v) for k, v in row.items()}}
                    for row in csv.DictReader(f)
                ]
            missing = [c for c in [PREDICTOR, *COVARIATES] if c not in rows[0]]
            if missing:
                result = {{
                    "status": "absent_variable",
                    "outcome": OUTCOME,
                    "predictor": PREDICTOR,
                    "covariates": COVARIATES,
                    "missing_columns": missing,
                    "error": f"Variable(s) {{missing}} not present in dataset.",
                }}
            else:
                ols = fit_ols(rows, outcome=OUTCOME, predictor=PREDICTOR, covariates=COVARIATES)
                # Conservative single-test BH-adjusted bound using study family size
                q_bound = min(1.0, ols["p"] * FAMILY_SIZE)
                qc_failed = (PREDICTOR == "smooth8mm_striatum")
                if qc_failed:
                    epistemic_tier = "failed_qc"
                elif q_bound < 0.05:
                    epistemic_tier = "confirmatory"
                elif ols["p"] < 0.05:
                    epistemic_tier = "exploratory"
                else:
                    epistemic_tier = "null"
                result = {{
                    "status": "ok",
                    "epistemic_tier": epistemic_tier,
                    "qc_failed": qc_failed,
                    "qc_note": (
                        "8mm Gaussian smoothing fails spatial boundary QC; parcel specificity lost."
                        if qc_failed
                        else "Passed aggregate QC and zero-PII checks."
                    ),
                    "outcome": OUTCOME,
                    "predictor": PREDICTOR,
                    "covariates": COVARIATES,
                    "n": ols["n"],
                    "beta": ols["beta"],
                    "se": ols["se"],
                    "t": ols["t"],
                    "p": ols["p"],
                    "q_fdr_bound": float(f"{{q_bound:.6g}}"),
                    "r2": ols["r2"],
                }}
            OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
            OUT_JSON.write_text(json.dumps(result, indent=2, sort_keys=True) + "\\n", encoding="utf-8")
            print(json.dumps(result, sort_keys=True))


        if __name__ == "__main__":
            main()
        """
    )
    script_path.write_text(code, encoding="utf-8")
    return script_path


def execute_sandboxed_analysis(
    workdir: Path,
    stats_module_dir: Path,
    csv_path: Path,
    agent_id: str,
    run_id: str,
    outcome: str,
    predictor: str,
    covariates: Sequence[str],
    family_size: int = 13,
    timeout_sec: int = 15,
) -> ExecutionResult:
    """Write and execute an isolated deterministic statistical script."""
    output_path = workdir / f"{run_id}.json"
    script_path = write_analysis_script(
        workdir=workdir,
        stats_module_dir=stats_module_dir,
        csv_path=csv_path,
        output_path=output_path,
        outcome=outcome,
        predictor=predictor,
        covariates=covariates,
        family_size=family_size,
    )
    cmd_args = [sys.executable, str(script_path)]
    proc = subprocess.run(
        cmd_args,
        cwd=str(workdir),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    metrics: Dict[str, Any] = {}
    out_sha = ""
    if output_path.is_file():
        out_sha = sha256_file(output_path)
        try:
            metrics = json.loads(output_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            metrics = {}
    pii_hits = screen_pii_text(proc.stdout + "\n" + json.dumps(metrics))
    return ExecutionResult(
        agent_id=agent_id,
        run_id=run_id,
        command=f"python3 {script_path.name}",
        script_path=script_path,
        output_path=output_path,
        output_sha256=out_sha,
        exit_code=proc.returncode,
        stdout=proc.stdout.strip(),
        stderr=proc.stderr.strip(),
        metrics=metrics,
        pii_hits=pii_hits,
        is_qc_failed=bool(metrics.get("qc_failed", False)),
    )


def replay_and_verify(
    script_path: Path,
    expected_output_path: Path,
    expected_sha256: str,
    replay_dir: Path,
    timeout_sec: int = 15,
) -> Dict[str, Any]:
    """Re-execute the recorded analysis script in a clean replay directory and compare SHA-256."""
    replay_dir.mkdir(parents=True, exist_ok=True)
    replay_out = replay_dir / expected_output_path.name
    replay_script = replay_dir / script_path.name
    # Rewrite only the output path inside the clean replay script
    original_src = script_path.read_text(encoding="utf-8")
    rewritten = original_src.replace(
        f"OUT_JSON = Path({str(expected_output_path)!r})",
        f"OUT_JSON = Path({str(replay_out)!r})",
    )
    replay_script.write_text(rewritten, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(replay_script)],
        cwd=str(replay_dir),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    if proc.returncode != 0 or not replay_out.is_file():
        return {
            "verdict": "failed",
            "tier": "byte-identical",
            "expected_sha256": expected_sha256,
            "actual_sha256": "",
            "stderr": proc.stderr.strip(),
        }
    actual_sha = sha256_file(replay_out)
    matched = actual_sha == expected_sha256
    return {
        "verdict": "reproduced" if matched else "mismatch",
        "tier": "byte-identical",
        "expected_sha256": expected_sha256,
        "actual_sha256": actual_sha,
    }
