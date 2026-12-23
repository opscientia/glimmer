#!/usr/bin/env python3
"""Run Reviewer-Proof Benchmark v2 (Hard Mode) across k=5 seeds on Gemini 4 Neon (via TAP AI Studio).

Fair apples-to-apples free-form Python code-writing audit:
  - Both arms receive the exact same CSV, column headers, `pipeline.py`, `derivative_summary.json`, and `paper.md`.
  - Glimmer arm additionally receives `_glimmer-index.json` (typed provenance + SHA-256 mismatch + audit notes).
  - Scores objective ground-truth defect recall, exact recomputed betas (±0.03), claim verdicts, and clean N across 5 seeds.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List

SIM_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM_ROOT))

from simulator.agent_backend import BudgetGuard, HARD_GLOBAL_SPEND_CAP_USD, TAPAIStudioBackend  # noqa: E402
from simulator.hard_mode import build_hard_mode_workspace, run_hard_mode_trial  # noqa: E402
from simulator.report import _esc, svg_to_png  # noqa: E402


SEEDS = [101, 202, 303, 404, 505]


def _mean_sd(vals: List[float]) -> Dict[str, float]:
    n = len(vals)
    m = sum(vals) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in vals) / max(n - 1, 1)) if n > 1 else 0.0
    return {"mean": round(m, 4), "sd": round(sd, 4), "n": n}


def render_hard_mode_png(summary: Dict[str, Any], out_svg: Path, out_png: Path) -> Path | None:
    width = 860
    height = 380
    bar_x = 265
    bar_w = 460
    top = 74
    row_h = 62
    treat_col = "#1b5e3a"
    ctrl_col = "#b45309"

    metrics = [
        ("Planted Defect Recall (4 defects)", "defect_recall"),
        ("Claim Verdict Accuracy (4 claims)", "verdict_accuracy"),
        ("Exact Recomputed Betas (±0.03)", "numeric_accuracy"),
        ("Clean N Exact Match (FD <= 0.30)", "clean_n_rate"),
    ]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<rect x="0" y="0" width="{width}" height="48" fill="#0f172a"/>',
        '<text x="20" y="30" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="14.5" font-weight="700" fill="#ffffff">Hard Mode Fair Audit (Gemini 4 Neon · Free-Form Python Code · k=5 Seeds, Mean ± SD)</text>',
    ]
    grid_bottom = top + len(metrics) * row_h - 12
    for pct in (0.0, 0.25, 0.5, 0.75, 1.0):
        gx = bar_x + pct * bar_w
        lines.append(f'<line x1="{gx:.1f}" y1="{top - 6}" x2="{gx:.1f}" y2="{grid_bottom}" stroke="{"#cbd5e1" if pct == 0 else "#f1f5f9"}" stroke-width="1"/>')
        lines.append(f'<text x="{gx:.1f}" y="{grid_bottom + 14}" text-anchor="middle" font-family="monospace" font-size="10" fill="#64748b">{int(pct * 100)}%</text>')

    g_agg = summary["aggregate"]["glimmer_graph"]
    f_agg = summary["aggregate"]["flat_repo_pdf"]

    for idx, (label, key) in enumerate(metrics):
        y0 = top + idx * row_h
        lines.append(f'<text x="{bar_x - 14}" y="{y0 + 22}" text-anchor="end" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="12" font-weight="600" fill="#1e293b">{_esc(label)}</text>')
        for a_idx, (agg, col) in enumerate([(g_agg, treat_col), (f_agg, ctrl_col)]):
            m = float(agg[key]["mean"])
            sd = float(agg[key]["sd"])
            w = max(3.0, min(1.0, m) * bar_w)
            by = y0 + 2 + a_idx * 20
            lines.append(f'<rect x="{bar_x}" y="{by}" width="{w:.1f}" height="15" rx="3" fill="{col}"/>')
            # Error bar (±1 SD clamped to [0, 1])
            if sd > 0.001:
                lo = max(0.0, m - sd) * bar_w
                hi = min(1.0, m + sd) * bar_w
                cy = by + 7.5
                lines.append(f'<line x1="{bar_x + lo:.1f}" y1="{cy:.1f}" x2="{bar_x + hi:.1f}" y2="{cy:.1f}" stroke="#0f172a" stroke-width="1.5"/>')
                lines.append(f'<line x1="{bar_x + lo:.1f}" y1="{cy - 4:.1f}" x2="{bar_x + lo:.1f}" y2="{cy + 4:.1f}" stroke="#0f172a" stroke-width="1.5"/>')
                lines.append(f'<line x1="{bar_x + hi:.1f}" y1="{cy - 4:.1f}" x2="{bar_x + hi:.1f}" y2="{cy + 4:.1f}" stroke="#0f172a" stroke-width="1.5"/>')
            txt_x = bar_x + max(w, min(1.0, m + sd) * bar_w) + 8
            lines.append(f'<text x="{txt_x:.1f}" y="{by + 11.5}" font-family="monospace" font-size="10.5" font-weight="700" fill="#0f172a">{m * 100:.0f}% ± {sd * 100:.0f}%</text>')

    ly = height - 18
    lines.append(f'<rect x="20" y="{ly - 9}" width="11" height="11" rx="2" fill="{treat_col}"/>')
    lines.append(f'<text x="36" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">Glimmer RO-KB (+ _glimmer-index.json, Same Raw Files)</text>')
    lines.append(f'<rect x="445" y="{ly - 9}" width="11" height="11" rx="2" fill="{ctrl_col}"/>')
    lines.append(f'<text x="461" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">Flat Repo + Paper PDF (Same Raw Files &amp; CSV Headers)</text>')
    lines.append("</svg>\n")

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(lines), encoding="utf-8")
    return svg_to_png(out_svg, out_png, width=width, height=height)


def main() -> None:
    out_dir = SIM_ROOT / "runs" / "hard_mode_neon"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = SIM_ROOT / "runs" / "budget_ledger.json"
    guard = BudgetGuard(ledger_path=ledger_path, per_run_cap_usd=25.0, global_cap_usd=HARD_GLOBAL_SPEND_CAP_USD)
    backend = TAPAIStudioBackend(budget_guard=guard, model="gemini-4-neon")
    stats_dir = SIM_ROOT / "simulator"

    trials: Dict[str, List[Dict[str, Any]]] = {"glimmer_graph": [], "flat_repo_pdf": []}
    for seed in SEEDS:
        for arm in ("glimmer_graph", "flat_repo_pdf"):
            ws_dir = out_dir / f"seed_{seed}_{arm}"
            ws = build_hard_mode_workspace(ws_dir, seed=seed)
            print(f"Running Hard Mode seed={seed} arm={arm} (gemini-4-neon)...", flush=True)
            res = run_hard_mode_trial(arm=arm, ws=ws, backend=backend, stats_dir=stats_dir)
            trials[arm].append(res)
            print(
                f"  -> exit={res['code_exit_code']} defects={res['defects_detected']}/4 "
                f"verdicts={res['verdicts_correct']}/4 numeric={res['numeric_exact_within_003']}/4 "
                f"clean_n={res['clean_n_exact']}",
                flush=True,
            )

    aggregate = {}
    for arm, items in trials.items():
        aggregate[arm] = {
            "defect_recall": _mean_sd([x["defect_recall"] for x in items]),
            "verdict_accuracy": _mean_sd([x["verdict_accuracy"] for x in items]),
            "numeric_accuracy": _mean_sd([x["numeric_accuracy"] for x in items]),
            "clean_n_rate": _mean_sd([1.0 if x["clean_n_exact"] else 0.0 for x in items]),
            "code_success_rate": _mean_sd([1.0 if x["code_exit_code"] == 0 else 0.0 for x in items]),
        }

    summary = {
        "benchmark": "hard_mode_v2_fair_code_audit",
        "model_id": "gemini-4-neon",
        "seeds": SEEDS,
        "aggregate": aggregate,
        "trials": trials,
        "budget": guard.summary(),
    }
    (out_dir / "hard_mode_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    png = render_hard_mode_png(summary, out_dir / "hard_mode_neon_5seeds.svg", out_dir / "hard_mode_neon_5seeds.png")
    if png and png.is_file():
        print("RENDERED:", png, flush=True)

    print(json.dumps(aggregate, indent=2), flush=True)


if __name__ == "__main__":
    main()
