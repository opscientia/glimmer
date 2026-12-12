#!/usr/bin/env python3
"""Render Nature/NeuroImage 4-panel Failure-Cliffs & Boundary-Conditions figure (`7.2 in` / `183 mm`)
for Exp 5 (`autonomous_discovery_exp5_stress_limits.json`).
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "DejaVu Sans", "Helvetica"],
    "font.size": 7.6,
    "axes.titlesize": 8.1,
    "axes.labelsize": 7.7,
    "xtick.labelsize": 6.9,
    "ytick.labelsize": 6.9,
    "legend.fontsize": 6.7,
    "axes.linewidth": 0.75,
    "xtick.major.width": 0.75,
    "ytick.major.width": 0.75,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

BLUE = "#0072B2"
VERMILION = "#D55E00"
GREEN = "#009E73"
SLATE = "#64748B"
AMBER = "#D97706"

HERE = Path(__file__).resolve().parent
RES_JSON = HERE / "results" / "autonomous_discovery_exp5_stress_limits.json"
OUT_PDF = HERE / "results" / "fig_autonomous_discovery_exp5_failure_cliffs.pdf"
OUT_PNG = HERE / "results" / "fig_autonomous_discovery_exp5_failure_cliffs.png"


def _despine(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def main() -> int:
    d = json.loads(RES_JSON.read_text(encoding="utf-8"))
    e5a = d["exp5a_uncurated_multihop_navigation_cliff"]
    e5b = d["exp5b_cryptographically_valid_semantic_adversaries"]
    e5c = d["exp5c_alpha_wealth_horizon_power_cliff"]
    e5d = d["exp5d_federated_tolerance_and_sybil_cliffs"]

    fig = plt.figure(figsize=(7.2, 5.65), facecolor="#FFFFFF")
    gs = fig.add_gridspec(2, 2, left=0.085, right=0.975, top=0.895, bottom=0.10, wspace=0.40, hspace=0.46)

    fig.suptitle(
        "Empirical Breaking Points and Statistical Ceilings of Autonomous Graph Discovery",
        fontsize=9.3, fontweight="bold", y=0.968, color="#111827",
    )

    # ── Panel a: Exp 5A — Uncurated 206-Node Graph Navigation Staircase (3 Retrieval Tiers, Non-100% Ceiling!)
    ax_a = fig.add_subplot(gs[0, 0])
    _despine(ax_a)
    vendors = [("gemini", "Gemini 3\nFlash"), ("claude", "Claude\nSonnet 5.5"), ("openai", "OpenAI\nGPT-6 Astra")]
    xa = np.arange(len(vendors) + 1)
    labels_a = [lbl for _, lbl in vendors] + ["3-vendor\nmean"]
    bm3 = [e5a["bm25_top3_only"]["by_vendor_accuracy_pct"][k] for k, _ in vendors] + [e5a["bm25_top3_only"]["overall_accuracy_pct"]]
    bm2h = [e5a["bm25_top8_plus_2hop"]["by_vendor_accuracy_pct"][k] for k, _ in vendors] + [e5a["bm25_top8_plus_2hop"]["overall_accuracy_pct"]]
    t3h = [e5a["typed_3hop_lineage"]["by_vendor_accuracy_pct"][k] for k, _ in vendors] + [e5a["typed_3hop_lineage"]["overall_accuracy_pct"]]

    wa = 0.24
    b1 = ax_a.bar(xa - wa, bm3, width=wa, color=SLATE, label="BM25 top-3 lexical")
    b2 = ax_a.bar(xa, bm2h, width=wa, color=AMBER, label="Untyped 2-hop (distractors)")
    b3 = ax_a.bar(xa + wa, t3h, width=wa, color=BLUE, label="Typed 3-hop lineage")
    for b, val in list(zip(b1, bm3)) + list(zip(b2, bm2h)) + list(zip(b3, t3h)):
        ax_a.text(b.get_x() + b.get_width() / 2, val + 1.8, f"{val:.0f}", ha="center", va="bottom", fontsize=5.8, color="#1F2937")

    ax_a.set_xticks(xa)
    ax_a.set_xticklabels(labels_a)
    ax_a.set_ylim(0, 138)
    ax_a.set_yticks([0, 25, 50, 75, 100])
    ax_a.set_ylabel("Uncurated navigation accuracy (%)")
    ax_a.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_a.set_axisbelow(True)
    ax_a.legend(frameon=False, loc="upper left", fontsize=6.1, handlelength=1.0, borderpad=0.05)
    ax_a.set_title("a  Uncurated 206-node retrieval cliff", loc="left", fontweight="bold", pad=8)

    # ── Panel b: Exp 5B — Cryptographically Valid, Scientifically Wrong Adversaries (8 subtle traps)
    ax_b = fig.add_subplot(gs[0, 1])
    _despine(ax_b)
    prose = e5b["prose_only_llm_review"]
    cg = e5b["glimmer_code_and_dag_review"]
    gates_b = [
        "Crypto doctor\nonly (7/7 pass)",
        "Prose-only\nLLM review",
        "Code + DAG\nsingle-LLM",
        "Code + DAG\n3-LLM quorum",
    ]
    vals_b = [
        e5b["crypto_doctor_only_overall_accuracy_pct"],
        prose["overall_accuracy_pct"],
        cg["overall_accuracy_pct"],
        cg["three_vendor_majority_ensemble_accuracy_pct"],
    ]
    cols_b = [VERMILION, SLATE, BLUE, GREEN]
    xb = np.arange(len(gates_b))
    bars_b = ax_b.bar(xb, vals_b, width=0.52, color=cols_b)
    for b, val in zip(bars_b, vals_b):
        ax_b.text(b.get_x() + b.get_width() / 2, val + 2.2, f"{val:.1f}%", ha="center", va="bottom", fontsize=6.4, fontweight="bold", color="#1F2937")

    ax_b.set_xticks(xb)
    ax_b.set_xticklabels(gates_b, fontsize=6.4)
    ax_b.set_ylim(0, 122)
    ax_b.set_yticks([0, 25, 50, 75, 100])
    ax_b.set_ylabel("Audit accuracy on 8 subtle traps (%)")
    ax_b.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_b.set_axisbelow(True)
    ax_b.set_title("b  SHA-256-valid causal & leakage bugs", loc="left", fontweight="bold", pad=8)

    # ── Panel c: Exp 5C — Alpha-Wealth & Statistical Power Decay (M = 10 -> 1,000 Hypotheses)
    ax_c = fig.add_subplot(gs[1, 0])
    _despine(ax_c)
    hc = e5c["horizon_curve"]
    ms = [r["m_hypotheses"] for r in hc]
    n_fdr = [r["naive_fdr_pct"] for r in hc]
    g_fdr = [r["glimmer_fdr_pct"] for r in hc]
    g_pow = [r["glimmer_true_signal_recall_pct"] for r in hc]

    ax_c.plot(ms, n_fdr, color=VERMILION, marker="^", markersize=3.8, linewidth=1.6, label="Naive loop FDR (p < 0.05)")
    ax_c.plot(ms, g_pow, color=BLUE, marker="o", markersize=3.8, linewidth=1.7, label="Glimmer true-signal power")
    ax_c.plot(ms, g_fdr, color=GREEN, marker="s", markersize=3.6, linewidth=1.5, label="Glimmer empirical FDR")

    ax_c.set_xscale("log")
    ax_c.set_xticks([10, 25, 50, 100, 250, 500, 1000])
    ax_c.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax_c.set_ylim(0, 134)
    ax_c.set_yticks([0, 25, 50, 75, 100])
    ax_c.set_xlabel("Cumulative hypotheses explored (M, log scale)")
    ax_c.set_ylabel("Rate across 800 campaigns (%)")
    ax_c.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_c.set_axisbelow(True)
    ax_c.legend(frameon=False, loc="upper left", ncol=1, fontsize=6.1, handlelength=1.2, borderpad=0.05, labelspacing=0.22)
    ax_c.set_title("c  Alpha-wealth power decay at fixed sample N", loc="left", fontweight="bold", pad=8)

    # ── Panel d: Exp 5D — Cross-GPU Stochastic Tolerance Blind Zone (rtol = 1.2%)
    ax_d = fig.add_subplot(gs[1, 1])
    _despine(ax_d)
    tc = e5d["stochastic_tolerance_blindzone_curve"]
    dx = [r["tamper_shift_pct"] for r in tc]
    det = [r["detection_rate_pct"] for r in tc]

    ax_d.axvspan(0.0, 1.2, color="#FEF3C7", alpha=0.65, lw=0)
    ax_d.plot(dx, det, color=BLUE, marker="o", markersize=4.0, linewidth=1.8)
    ax_d.axvline(1.2, color=AMBER, linestyle="--", linewidth=0.9)
    ax_d.text(0.60, 84, "Cross-GPU noise\nblind zone\n(< 1.2% rtol)", ha="center", va="center", fontsize=6.2, color="#92400E", fontweight="bold")
    ax_d.text(3.2, 86, "Deterministic catch\nregime (> 2% shift)", ha="center", va="center", fontsize=6.3, color=BLUE, fontweight="bold")

    ax_d.set_xlim(-0.1, 5.2)
    ax_d.set_ylim(0, 112)
    ax_d.set_yticks([0, 25, 50, 75, 100])
    ax_d.set_xlabel("Adversarial worker metric perturbation (%)")
    ax_d.set_ylabel("Tier-3 rerun catch rate (%)")
    ax_d.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_d.set_axisbelow(True)
    ax_d.set_title("d  Stochastic GPU tolerance vs. subtle tampering", loc="left", fontweight="bold", pad=8)

    fig.savefig(OUT_PDF)
    fig.savefig(OUT_PNG, dpi=400)
    print(f"Saved {OUT_PDF} and {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
