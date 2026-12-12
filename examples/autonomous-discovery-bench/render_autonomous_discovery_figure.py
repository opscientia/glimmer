#!/usr/bin/env python3
"""Render publication-grade 4-panel figure (`7.2 in` / `183 mm` Nature/NeuroImage double-column)
for the Cross-Vendor Autonomous Scientific Discovery Benchmark (Exp 1-4).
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
    "xtick.labelsize": 7.0,
    "ytick.labelsize": 7.0,
    "legend.fontsize": 6.8,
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
RES_JSON = HERE / "results" / "autonomous_discovery_exp1_4_summary.json"
OUT_PDF = HERE / "results" / "fig_autonomous_discovery_exp1_4.pdf"
OUT_PNG = HERE / "results" / "fig_autonomous_discovery_exp1_4.png"


def _despine(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def main() -> int:
    d = json.loads(RES_JSON.read_text(encoding="utf-8"))
    e1 = d["exp1_three_arm_live_ablation"]
    e2 = d["exp2_cross_vendor_relay_and_review"]
    e3 = d["exp3_epistemic_fdr_vs_phacking"]
    e4 = d["exp4_federated_custody_and_61tb_annex"]

    fig = plt.figure(figsize=(7.2, 5.55), facecolor="#FFFFFF")
    gs = fig.add_gridspec(2, 2, left=0.082, right=0.975, top=0.895, bottom=0.095, wspace=0.47, hspace=0.45)

    fig.suptitle(
        "Epistemically Bounded Autonomous Discovery Across Three Frontier Model Families",
        fontsize=9.4, fontweight="bold", y=0.968, color="#111827",
    )

    # ── Panel a: Exp 1 — 3-Arm Live Cross-Vendor Factual Accuracy
    ax_a = fig.add_subplot(gs[0, 0])
    _despine(ax_a)
    arms = [
        ("arm_a_raw_repo", "Raw repo\n(flat files)"),
        ("arm_b_datalad_only", "DataLad\nonly"),
        ("arm_c_glimmer_datalad_aex", "Glimmer +\nDataLad + AEX"),
    ]
    x = np.arange(len(arms))
    w = 0.23
    vendor_meta = [
        ("gemini", "Gemini 3 Flash", SLATE),
        ("claude", "Claude Sonnet 5.5", AMBER),
        ("openai", "OpenAI GPT-6 Astra", BLUE),
    ]
    for idx_v, (vk, vlbl, col) in enumerate(vendor_meta):
        vals = [e1[ak]["by_vendor"][vk]["accuracy_pct"] for ak, _ in arms]
        bars = ax_a.bar(x + (idx_v - 1) * w, vals, width=w, color=col, edgecolor="none", label=vlbl)
        for b, val in zip(bars, vals):
            ax_a.text(b.get_x() + b.get_width() / 2, val + 2.0, f"{val:.0f}", ha="center", va="bottom", fontsize=6.3, color="#1F2937")

    ax_a.set_xticks(x)
    ax_a.set_xticklabels([lbl for _, lbl in arms])
    ax_a.set_ylim(0, 134)
    ax_a.set_yticks([0, 25, 50, 75, 100])
    ax_a.set_ylabel("Ground-truth task accuracy (%)")
    ax_a.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_a.set_axisbelow(True)
    ax_a.legend(frameon=False, loc="upper left", ncol=2, columnspacing=0.8, handlelength=1.0, borderpad=0.05)
    ax_a.set_title("a  Three-arm accuracy (54 live runs)", loc="left", fontweight="bold", pad=8)

    # ── Panel b: Exp 2 — 9-Round Cross-Vendor Relay Context Trajectory
    ax_b = fig.add_subplot(gs[0, 1])
    _despine(ax_b)
    rounds_u = e2["unstructured_relay"]["rounds"]
    rounds_g = e2["glimmer_relay"]["rounds"]
    rx = np.arange(1, len(rounds_u) + 1)
    u_tok = [r["prompt_tokens"] / 1000.0 for r in rounds_u]
    g_tok = [r["prompt_tokens"] / 1000.0 for r in rounds_g]

    ax_b.plot(rx, u_tok, color=VERMILION, marker="o", markersize=3.8, linewidth=1.6)
    ax_b.plot(rx, g_tok, color=BLUE, marker="s", markersize=3.8, linewidth=1.8)
    ax_b.text(rx[-1], u_tok[-1] + 0.65, f"Unstructured relay ({u_tok[-1]:.1f}k tok)", ha="right", va="bottom", fontsize=6.7, color=VERMILION, fontweight="bold")
    red_x = e2["glimmer_relay"]["token_reduction_factor_x"]
    ax_b.text(rx[-1], g_tok[-1] + 0.65, f"Glimmer graph ({g_tok[-1]:.2f}k tok, {red_x:.1f}x smaller)", ha="right", va="bottom", fontsize=6.7, color=BLUE, fontweight="bold")

    ax_b.set_xticks(rx)
    ax_b.set_xticklabels([f"R{i}\n{r['vendor'][:3].title()}" for i, r in enumerate(rounds_g, 1)], fontsize=6.3)
    ax_b.set_ylim(0, 15.2)
    ax_b.set_ylabel("Prompt context per handoff (k tokens)")
    ax_b.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_b.set_axisbelow(True)
    ax_b.set_title("b  Cross-vendor handoff bloat vs. O(1) graph", loc="left", fontweight="bold", pad=8)

    # ── Panel c: Exp 3 — Epistemically Bounded Self-Improvement vs. Naive Autonomous p-Hacking
    ax_c = fig.add_subplot(gs[1, 0])
    _despine(ax_c)
    metrics_c = ["False discovery\nrate (%)", "Holdout\nreplication (%)", "Null results\npreserved (%)"]
    naive_vals = [
        e3["naive_autonomous_loop"]["empirical_fdr_pct"],
        e3["naive_autonomous_loop"]["out_of_sample_replication_pct"],
        e3["naive_autonomous_loop"]["null_retention_in_graph_pct"],
    ]
    glim_vals = [
        e3["glimmer_epistemically_bounded_loop"]["empirical_fdr_pct"],
        e3["glimmer_epistemically_bounded_loop"]["out_of_sample_replication_pct"],
        e3["glimmer_epistemically_bounded_loop"]["null_retention_in_graph_pct"],
    ]
    xc = np.arange(len(metrics_c))
    wc = 0.30
    b1 = ax_c.bar(xc - wc / 2, naive_vals, width=wc, color=VERMILION, label="Naive loop (p < 0.05 filter)")
    b2 = ax_c.bar(xc + wc / 2, glim_vals, width=wc, color=GREEN, label="Glimmer cumulative BH-FDR")
    for b, val in list(zip(b1, naive_vals)) + list(zip(b2, glim_vals)):
        y_txt = max(val, 5.0) + 2.2 if val < 5.0 else val + 2.0
        ax_c.text(b.get_x() + b.get_width() / 2, y_txt, f"{val:.1f}%", ha="center", va="bottom", fontsize=6.2, color="#1F2937")

    ax_c.axhline(5.0, color=SLATE, linestyle="--", linewidth=0.75)
    ax_c.text(0.47, 21.0, "5% FDR\ntarget", fontsize=5.9, color=SLATE, ha="center")
    ax_c.annotate("", xy=(0.47, 5.5), xytext=(0.47, 19.5), arrowprops=dict(arrowstyle="->", lw=0.65, color=SLATE))
    ax_c.set_xticks(xc)
    ax_c.set_xticklabels(metrics_c, fontsize=6.6)
    ax_c.set_xlim(-0.52, 2.52)
    ax_c.set_ylim(0, 134)
    ax_c.set_yticks([0, 25, 50, 75, 100])
    ax_c.set_ylabel("Percentage (500 campaigns)")
    ax_c.yaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_c.set_axisbelow(True)
    ax_c.legend(frameon=False, loc="upper left", fontsize=6.5, handlelength=1.0, borderpad=0.05)
    ax_c.set_title("c  Preventing autonomous p-hacking", loc="left", fontweight="bold", pad=8)

    # ── Panel d: Exp 2B & Exp 4 — Governance, Adversarial Review & 61.75 TB Zero-Download Verification
    ax_d = fig.add_subplot(gs[1, 1])
    _despine(ax_d)
    rev = e2["adversarial_review"]
    fed = e4["federated_custody_and_byzantine_pool"]
    anx = e4["zero_download_61tb_annex_verification"]

    cats_d = [
        "Same-model review\n(ungrounded)",
        "Cross-vendor review\n(Glimmer graph)",
        "IRB enclave\ncustody isolation",
        "Corrupted volunteer\nworker detection",
    ]
    vals_d = [
        rev["ungrounded_same_model_accuracy_pct"],
        rev["cross_vendor_glimmer_accuracy_pct"],
        fed["custody_isolation_pct"],
        fed["byzantine_detection_recall_pct"],
    ]
    cols_d = [SLATE, BLUE, GREEN, GREEN]
    yd = np.arange(len(cats_d))
    bars_d = ax_d.barh(yd, vals_d, height=0.50, color=cols_d)
    for b, val in zip(bars_d, vals_d):
        ax_d.text(val + 1.8, b.get_y() + b.get_height() / 2, f"{val:.1f}%", va="center", ha="left", fontsize=6.6, fontweight="bold", color="#1F2937")

    ax_d.set_yticks(yd)
    ax_d.set_yticklabels(cats_d, fontsize=6.7)
    ax_d.invert_yaxis()
    ax_d.set_xlim(0, 120)
    ax_d.set_xticks([0, 25, 50, 75, 100])
    ax_d.set_xlabel("Gate accuracy / enforcement rate (%)")
    ax_d.xaxis.grid(True, alpha=0.16, linewidth=0.5)
    ax_d.set_axisbelow(True)
    ax_d.set_title(
        f"d  Federated gates & 61.75 TB audit ({anx['glimmer_doctor_latency_ms']:.0f} ms)",
        loc="left", fontweight="bold", pad=8,
    )

    fig.savefig(OUT_PDF)
    fig.savefig(OUT_PNG, dpi=400)
    print(f"Saved {OUT_PDF} and {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
