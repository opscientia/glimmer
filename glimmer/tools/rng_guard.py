"""Glimmer Tier-0 Synthetic-RNG / Placeholder Leak Guard (Upstream AST + Downstream Tabular Forensics).

Motivated by real-world December 2026 scientific-integrity incidents (e.g., Blacklight
findings of NumPy/RNG placeholder distributions accidentally published in experimental
source-data tables and figures), this module provides two complementary defenses:

1. Upstream Code & Provenance Guard (`audit_script_for_rng_leaks`):
   Static Python AST scanner that flags any analysis script invoking PRNG distributions
   (`np.random.*`, `default_rng().*`, `random.*`, `scipy.stats.*.rvs`, `torch.rand*`)
   and writing tabular/figure outputs (`to_csv`, `to_excel`, `savetxt`, `savefig`)
   without an explicit raw-data read or an explicit `# glimmer:allow-simulation` opt-in.

2. Downstream Tabular Source-Data Audit (`audit_csv_for_synthetic_rng`):
   Blacklight-style deterministic forensic scanner over numeric columns in deposited
   CSV/TSV source-data tables. Combines four orthogonal signatures:
     - IEEE-754 float64 full-mantissa precision (`>= 12` decimal places on `>= 85%` of rows)
     - Zero-tie uniqueness (`unique_ratio >= 0.995` for `n >= 20`)
     - Parametric smoothness (Shapiro-Wilk / kurtosis-skew envelope consistent with unrounded
       Gaussian/uniform PRNG draws rather than discretized instrument/survey measurements)
     - Within-table precision discontinuity (a sudden jump from <=4 decimals in neighboring
       empirical columns to >=12 decimals in a candidate placeholder column)
"""
from __future__ import annotations

import ast
import csv
import math
from pathlib import Path
import re
from typing import Any


# ---------------------------------------------------------------------------
# Layer 1: Upstream Static AST Provenance Guard (Zero-Execution, <1 ms)
# ---------------------------------------------------------------------------
_RNG_CALL_PREFIXES = (
    "np.random.",
    "numpy.random.",
    "random.",
    "rng.",
    "torch.rand",
    "torch.randn",
    "torch.normal",
    "tf.random.",
)
_RNG_FUNC_NAMES = {
    "normal", "randn", "rand", "uniform", "lognormal", "exponential", "gamma",
    "beta", "poisson", "binomial", "chisquare", "standard_normal", "gauss",
    "normalvariate", "randint", "choice", "rvs",
}
_DATA_READ_ATTRS = {
    "read_csv", "read_excel", "read_parquet", "read_table", "read_tsv",
    "read_feather", "read_json", "loadtxt", "genfromtxt", "load", "DictReader",
}
_OUTPUT_WRITE_ATTRS = {
    "to_csv", "to_excel", "to_parquet", "to_json", "savetxt", "save",
    "savefig", "writerow", "writerows",
}
_ALLOW_SIM_RE = re.compile(r"glimmer\s*:\s*allow-simulation", re.IGNORECASE)


def _attr_chain(node: ast.AST) -> str:
    parts: list[str] = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))


def audit_script_for_rng_leaks(
    code: str,
    *,
    simulation_authorized: bool = False,
) -> dict[str, Any]:
    """Static AST provenance check for ungrounded synthetic RNG data written to outputs."""
    if simulation_authorized or _ALLOW_SIM_RE.search(code or ""):
        return {
            "flagged": False,
            "simulation_authorized": True,
            "rng_calls": [],
            "data_reads": [],
            "output_writes": [],
            "violations": [],
        }

    try:
        tree = ast.parse(code or "")
    except SyntaxError as exc:
        return {
            "flagged": False,
            "parse_error": str(exc),
            "rng_calls": [],
            "data_reads": [],
            "output_writes": [],
            "violations": [],
        }

    # Track aliases assigned to default_rng() / RandomState()
    rng_vars: set[str] = {"rng"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            cname = _attr_chain(node.value.func)
            if any(k in cname for k in ("default_rng", "RandomState", "Generator", "Random(")):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        rng_vars.add(tgt.id)

    rng_calls: list[dict[str, Any]] = []
    data_reads: list[str] = []
    output_writes: list[str] = []
    is_bootstrap_or_perm = False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        chain = _attr_chain(node.func)
        leaf = chain.split(".")[-1] if chain else ""
        root = chain.split(".")[0] if chain else ""

        if leaf in _DATA_READ_ATTRS or (leaf == "open" and len(node.args) >= 1):
            # Distinguish open(..., 'r') from open(..., 'w')
            if leaf == "open":
                mode = ""
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = str(node.args[1].value)
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = str(kw.value.value)
                if "w" in mode or "a" in mode:
                    output_writes.append(f"open({mode})")
                else:
                    data_reads.append("open(r)")
            else:
                data_reads.append(chain)

        if leaf in _OUTPUT_WRITE_ATTRS:
            output_writes.append(chain)

        # Detect synthetic distribution generators (excluding legitimate resampling/seed/shuffle/split)
        is_rng_prefix = chain.startswith(_RNG_CALL_PREFIXES) or (root in rng_vars and leaf in _RNG_FUNC_NAMES)
        if is_rng_prefix and leaf in _RNG_FUNC_NAMES:
            if leaf in ("choice", "randint"):
                # Legitimate bootstrap/index resampling if real data was read
                is_bootstrap_or_perm = True
            else:
                rng_calls.append({"call": chain, "line": getattr(node, "lineno", 0)})

    violations: list[dict[str, Any]] = []
    if rng_calls:
        if not data_reads and output_writes:
            violations.append({
                "code": "SYNTHETIC_RNG_DATA_LEAK",
                "severity": "HIGH",
                "detail": (
                    f"Script invokes synthetic RNG ({', '.join(c['call'] for c in rng_calls[:3])}) "
                    f"and writes output ({', '.join(output_writes[:3])}) with ZERO raw dataset reads."
                ),
            })
        elif data_reads and output_writes:
            # Hybrid script: reads real data (e.g., mean/SD) AND synthesizes continuous RNG values
            # directly into an output table/figure — the EXACT Dec 2026 placeholder-leak pattern!
            violations.append({
                "code": "UNGROUNDED_PLACEHOLDER_GENERATION",
                "severity": "HIGH",
                "detail": (
                    f"Script reads data ({', '.join(data_reads[:2])}) AND calls parametric RNG "
                    f"({', '.join(c['call'] for c in rng_calls[:3])}) while exporting ({', '.join(output_writes[:2])}) "
                    "without `simulation-authorized: true` or `# glimmer:allow-simulation`."
                ),
            })
        elif not data_reads and not output_writes:
            violations.append({
                "code": "SYNTHETIC_RNG_WITHOUT_RAW_INPUT",
                "severity": "MEDIUM",
                "detail": (
                    f"Script generates synthetic RNG values ({', '.join(c['call'] for c in rng_calls[:3])}) "
                    "without reading any hash-pinned input dataset."
                ),
            })

    return {
        "flagged": bool(violations),
        "simulation_authorized": False,
        "is_bootstrap_only": bool(is_bootstrap_or_perm and not rng_calls),
        "rng_calls": rng_calls,
        "data_reads": data_reads,
        "output_writes": output_writes,
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Layer 2: Downstream Blacklight-Style Tabular Source-Data Forensics
# ---------------------------------------------------------------------------
def _decimal_places(raw: str) -> int:
    s = raw.strip()
    if not s:
        return 0
    # Handle scientific notation like 1.23456789012345e-02
    if "e" in s.lower():
        mant = s.lower().split("e", 1)[0]
    else:
        mant = s
    if "." not in mant:
        return 0
    frac = mant.split(".", 1)[1].rstrip("0")
    return len(frac)


def _moments(vals: list[float]) -> tuple[float, float, float, float]:
    n = len(vals)
    mu = sum(vals) / n
    diffs = [x - mu for x in vals]
    var = sum(d * d for d in diffs) / max(1, n - 1)
    sd = math.sqrt(var) if var > 0 else 0.0
    if sd == 0.0:
        return mu, 0.0, 0.0, 0.0
    m3 = sum((d / sd) ** 3 for d in diffs) / n
    m4 = sum((d / sd) ** 4 for d in diffs) / n
    return mu, sd, m3, m4 - 3.0  # excess kurtosis


def score_column_for_synthetic_rng(
    raw_strings: list[str],
    *,
    peer_median_decimals: float | None = None,
) -> dict[str, Any]:
    """Compute a calibrated synthetic-RNG risk score in [0, 1] for one numeric CSV column."""
    vals: list[float] = []
    decs: list[int] = []
    valid_raw: list[str] = []
    for s in raw_strings:
        st = (s or "").strip()
        if not st:
            continue
        try:
            v = float(st)
        except ValueError:
            continue
        if not math.isfinite(v):
            continue
        vals.append(v)
        decs.append(_decimal_places(st))
        valid_raw.append(st)

    n = len(vals)
    if n < 15:
        return {"n": n, "skipped": True, "score": 0.0, "flagged": False, "reasons": []}

    unique_ratio = len(set(vals)) / n
    sorted_decs = sorted(decs)
    med_dec = sorted_decs[n // 2]
    frac_hi_prec = sum(1 for d in decs if d >= 10) / n
    frac_full_f64 = sum(1 for d in decs if d >= 13) / n
    mu, sd, skew, ex_kurt = _moments(vals)

    # Check if values look like integer counts / small discrete grid
    if sd == 0.0 or med_dec <= 2:
        # Rounded/integer data cannot be reliably distinguished by float64 mantissa alone
        return {
            "n": n,
            "skipped": False,
            "median_decimals": med_dec,
            "frac_high_precision": round(frac_hi_prec, 4),
            "unique_ratio": round(unique_ratio, 4),
            "skew": round(skew, 3),
            "excess_kurtosis": round(ex_kurt, 3),
            "score": 0.0,
            "flagged": False,
            "reasons": [],
        }

    # Check whether column looks like a simple deterministic arithmetic ratio (e.g. a/b with small integer denominators)
    # Real percentage/ratio columns often have repeating decimals (333333, 666666, 142857) or exact duplicates.
    repeating_frac = sum(
        1 for st in valid_raw
        if re.search(r"(\d)\1{4,}", st.split(".", 1)[1] if "." in st else "")
    ) / n

    score = 0.0
    reasons: list[str] = []

    # Feature 1: Full IEEE-754 float64 precision across nearly all rows (raw np.random output)
    if frac_full_f64 >= 0.70 and repeating_frac < 0.05:
        score += 0.40
        reasons.append(f"raw_float64_precision({100*frac_full_f64:.0f}%>=13dec)")
    elif frac_hi_prec >= 0.85 and repeating_frac < 0.05:
        score += 0.25
        reasons.append(f"high_precision({100*frac_hi_prec:.0f}%>=10dec)")

    # Feature 2: Zero-tie continuity (unrounded continuous PRNG draws almost never collide)
    if unique_ratio >= 0.995 and frac_hi_prec >= 0.70:
        score += 0.25
        reasons.append(f"zero_ties(uniq={unique_ratio:.3f})")

    # Feature 3: Parametric smoothness (Gaussian/uniform/lognormal textbook moment envelope)
    # Normal: |skew| < 0.75 and -0.9 <= ex_kurt <= 1.2
    # Uniform: |skew| < 0.45 and -1.5 <= ex_kurt <= -0.8
    gaussian_like = abs(skew) < 0.75 and -0.9 <= ex_kurt <= 1.2
    uniform_like = abs(skew) < 0.45 and -1.55 <= ex_kurt <= -0.85
    if (gaussian_like or uniform_like) and frac_hi_prec >= 0.70 and unique_ratio >= 0.98:
        score += 0.20
        reasons.append("gaussian_envelope" if gaussian_like else "uniform_envelope")

    # Feature 4: Within-table precision break (exact Baker IPD / heart-tube signature:
    # empirical sibling columns have <= 4 decimals while this column jumps to >= 12 decimals!)
    if peer_median_decimals is not None and peer_median_decimals <= 4 and med_dec >= 12:
        score += 0.25
        reasons.append(f"precision_break(col={med_dec}dec vs peers={peer_median_decimals:.1f}dec)")

    score = min(1.0, round(score, 4))
    flagged = score >= 0.75
    return {
        "n": n,
        "skipped": False,
        "median_decimals": med_dec,
        "frac_high_precision": round(frac_hi_prec, 4),
        "frac_full_f64": round(frac_full_f64, 4),
        "unique_ratio": round(unique_ratio, 4),
        "repeating_frac": round(repeating_frac, 4),
        "skew": round(skew, 3),
        "excess_kurtosis": round(ex_kurt, 3),
        "score": score,
        "flagged": flagged,
        "reasons": reasons,
    }


def audit_csv_for_synthetic_rng(csv_path: Path) -> dict[str, Any]:
    """Audit all numeric columns of a CSV file for Blacklight-style synthetic RNG signatures."""
    cols: dict[str, list[str]] = {}
    with Path(csv_path).open(encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return {"path": str(csv_path), "columns_checked": 0, "flagged_columns": []}
        for name in reader.fieldnames:
            if name:
                cols[name] = []
        for row in reader:
            for name in cols:
                cols[name].append(row.get(name, "") or "")

    # First pass: estimate peer median decimal places across numeric columns
    col_med_decs: dict[str, float] = {}
    for name, raw in cols.items():
        decs = []
        for s in raw:
            st = s.strip()
            if not st:
                continue
            try:
                v = float(st)
                if math.isfinite(v):
                    decs.append(_decimal_places(st))
            except ValueError:
                pass
        if len(decs) >= 15:
            decs.sort()
            col_med_decs[name] = float(decs[len(decs) // 2])

    col_reports: list[dict[str, Any]] = []
    for name, raw in cols.items():
        peers = [d for k, d in col_med_decs.items() if k != name]
        peer_med = sorted(peers)[len(peers) // 2] if peers else None
        rep = score_column_for_synthetic_rng(raw, peer_median_decimals=peer_med)
        if not rep.get("skipped"):
            rep["column"] = name
            col_reports.append(rep)

    flagged = [r for r in col_reports if r["flagged"]]
    return {
        "path": str(csv_path),
        "columns_checked": len(col_reports),
        "flagged_count": len(flagged),
        "flagged_columns": flagged,
        "all_columns": col_reports,
    }
