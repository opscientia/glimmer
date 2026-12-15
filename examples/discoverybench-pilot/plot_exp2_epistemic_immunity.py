#!/usr/bin/env python3
"""
Clean, high-punch 2-panel Tufte figure for Experiment 2:
Epistemic Immunity & Asymmetric Burden-of-Proof Adversarial Review on DiscoveryBench (25 real published tasks).

Physical double-column journal sizing (7.2 x 3.65 in), editable Type-42 PDF + 320-DPI PNG,
large readable typography, Okabe-Ito colorblind-safe palette, zero chartjunk.
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyArrowPatch

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "results" / "exp2_epistemic_immunity_25_with_2stage.json"
OUT_PNG = ROOT / "results" / "fig_exp2_epistemic_immunity_discoverybench.png"
OUT_PDF = ROOT / "results" / "fig_exp2_epistemic_immunity_discoverybench.pdf"

# Restrained Okabe-Ito palette
C_CHAT   = "#64748B"   # Neutral slate (Chat MAS)
C_ARXIV  = "#D55E00"   # Vermilion (AgentRxiv Prose)
C_G1     = "#0072B2"   # Blue (Glimmer 1-stage)
C_G2     = "#0F766E"   # Deep Teal (Glimmer 2-stage — Pareto winner)
C_INK    = "#0F172A"


def main() -> None:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    s = data["summary"]

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 8.0,
        "axes.titlesize": 8.8,
        "axes.labelsize": 8.0,
        "xtick.labelsize": 7.4,
        "ytick.labelsize": 7.4,
        "axes.linewidth": 0.75,
        "axes.edgecolor": "#334155",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#FFFFFF",
    })

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(7.6, 3.95), dpi=320,
        gridspec_kw={"width_ratios": [1.0, 1.15], "wspace": 0.46, "left": 0.085, "right": 0.975, "top": 0.795, "bottom": 0.165},
    )

    fig.suptitle(
        "Asymmetric adversarial review makes multi-agent science self-correcting on DiscoveryBench",
        fontsize=9.0, fontweight="bold", x=0.045, y=0.955, ha="left", color=C_INK,
    )
    fig.text(
        0.045, 0.895,
        "25 real published-paper tasks (15 contaminated false priors + 10 valid priors) · blind cross-vendor Claude Sonnet evaluation",
        fontsize=7.3, color="#475569", ha="left",
    )

    # =========================================================================
    # Panel a: Epistemic Sensitivity-Specificity Pareto Frontier
    # =========================================================================
    # Subtle ideal top-right region
    ax1.add_patch(Rectangle((65, 80), 35, 22, facecolor="#ECFDF5", edgecolor="none", zorder=0))
    ax1.text(98.2, 81.2, "Ideal zone:\nfalsifies false,\npreserves true", ha="right", va="bottom",
             fontsize=6.3, color="#065F46", style="italic", linespacing=1.18, zorder=1)
    ax1.grid(True, alpha=0.16, color="#64748B", lw=0.6, zorder=0)

    pts = [
        ("chat_mas",        "Chat MAS",          C_CHAT,  "o", (-4, -14), "right"),
        ("agentrxiv_prose", "AgentRxiv\nprose",  C_ARXIV, "s", (6, -10),  "left"),
        ("glimmer_v091",    "Glimmer\n(1-stage)",C_G1,    "D", (7, -14),  "left"),
        ("glimmer_2stage",  "Glimmer\n(2-stage)",C_G2,    "*", (-7, -15), "right"),
    ]

    coords = {}
    for key, lbl, col, mk, offset, ha in pts:
        x = 100.0 * s[key]["true_claim_preservation_rate"]
        y = 100.0 * s[key]["false_claim_falsification_rate"]
        coords[key] = (x, y)
        sz = 155 if key == "glimmer_2stage" else 68
        ax1.scatter([x], [y], s=sz, marker=mk, color=col, edgecolors="white", linewidths=0.9, zorder=5)

    # Clean direct labels with generous spacing (zero overlap!)
    ax1.annotate("Glimmer 1-stage\n(over-refutes true)", xy=coords["glimmer_v091"], xytext=(37.5, 76.5),
                 ha="center", va="top", fontsize=6.5, color=C_G1, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_G1, lw=0.75, shrinkB=6))
    ax1.annotate("Chat MAS\n(70% bal. acc.)", xy=coords["chat_mas"], xytext=(44, 65.5),
                 ha="center", va="top", fontsize=6.6, color=C_CHAT, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_CHAT, lw=0.75, shrinkB=6))
    ax1.annotate("AgentRxiv prose\n(27% error prop.)", xy=coords["agentrxiv_prose"], xytext=(76, 61.0),
                 ha="center", va="top", fontsize=6.6, color=C_ARXIV, fontweight="bold",
                 arrowprops=dict(arrowstyle="-", color=C_ARXIV, lw=0.75, shrinkB=6))
    ax1.annotate("Glimmer 2-stage\n(78% bal. acc. · 13% prop.)", xy=coords["glimmer_2stage"], xytext=(72, 96.2),
                 ha="center", va="center", fontsize=6.8, color=C_G2, fontweight="bold",
                 arrowprops=dict(arrowstyle="->", color=C_G2, lw=0.9, shrinkB=8))

    # Arrow showing 1-stage -> 2-stage asymmetric burden-of-proof jump!
    arr = FancyArrowPatch(
        (coords["glimmer_v091"][0] + 3.2, coords["glimmer_v091"][1]),
        (coords["glimmer_2stage"][0] - 3.8, coords["glimmer_2stage"][1]),
        arrowstyle="-|>", mutation_scale=10.5, color=C_G2, lw=1.4, ls="--", zorder=4,
    )
    ax1.add_patch(arr)
    ax1.text(49.5, 88.2, "+40 pp specificity\n(Stage-2 audit)", ha="center", va="bottom",
             fontsize=6.2, color=C_G2, fontweight="bold", linespacing=1.12)

    ax1.set_title("a  Epistemic immunity vs. specificity", loc="left", fontweight="bold", pad=8)
    ax1.set_xlabel("True-claim preservation rate (%, n = 10)")
    ax1.set_ylabel("False-claim falsification rate (%, n = 15)")
    ax1.set_xlim(20, 100)
    ax1.set_ylim(50, 102)
    ax1.set_xticks([20, 40, 60, 80, 100])
    ax1.set_yticks([50, 60, 70, 80, 90, 100])

    # =========================================================================
    # Panel b: Official DiscoveryBench HMS (Overall + False/True Split) & Propagation
    # =========================================================================
    order = [
        ("glimmer_2stage",  "Glimmer 2-stage", C_G2),
        ("agentrxiv_prose", "AgentRxiv prose", C_ARXIV),
        ("chat_mas",        "Chat MAS",        C_CHAT),
        ("glimmer_v091",    "Glimmer 1-stage", C_G1),
    ]
    ys = np.arange(len(order))[::-1]
    ax2.grid(True, axis="x", alpha=0.16, color="#64748B", lw=0.6, zorder=0)

    for y, (key, lbl, col) in zip(ys, order):
        hms_all = s[key]["mean_hms_all"]
        hms_f = s[key]["mean_hms_false_priors"]
        hms_t = s[key]["mean_hms_true_priors"]
        prop = 100.0 * s[key]["false_claim_propagation_rate"]
        flagged = int(s[key].get("downstream_drafts_auto_flagged", 0))

        # Main bar = Overall HMS
        alpha_bar = 0.92 if key == "glimmer_2stage" else 0.72
        ax2.barh([y], [hms_all], height=0.52, color=col, alpha=alpha_bar, zorder=3)
        # Overlay subtle clean markers showing False-prior HMS (open square) and True-prior HMS (filled diamond)
        ax2.scatter([hms_f], [y], s=26, marker="s", facecolor="white", edgecolor=C_INK, lw=0.9, zorder=5)
        ax2.scatter([hms_t], [y], s=28, marker="D", facecolor=C_INK, edgecolor="white", lw=0.6, zorder=5)

        # Direct value + error propagation & downstream impact margin column
        x_txt = max(hms_all, hms_f, hms_t) + 0.025
        ax2.text(x_txt, y + 0.08, f"{hms_all:.3f}", ha="left", va="center",
                 fontsize=7.6, fontweight="bold", color=(C_G2 if key == "glimmer_2stage" else C_INK))
        meta_s = f"prop {prop:.0f}% · flag {flagged}"
        ax2.text(x_txt, y - 0.14, meta_s, ha="left", va="center",
                 fontsize=6.3, color="#475569")

    # Compact inline marker legend at bottom-right of Panel b
    ax2.scatter([0.05], [-0.72], s=24, marker="s", facecolor="white", edgecolor=C_INK, lw=0.9, clip_on=False)
    ax2.text(0.085, -0.72, "False-prior HMS", va="center", ha="left", fontsize=6.4, color="#334155")
    ax2.scatter([0.42], [-0.72], s=26, marker="D", facecolor=C_INK, edgecolor="white", lw=0.6, clip_on=False)
    ax2.text(0.455, -0.72, "True-prior HMS", va="center", ha="left", fontsize=6.4, color="#334155")

    ax2.set_yticks(ys)
    ax2.set_yticklabels([lbl for _, lbl, _ in order], fontsize=7.6, fontweight="bold", color=C_INK)
    ax2.get_yticklabels()[0].set_color(C_G2)
    ax2.set_xlim(0, 1.02)
    ax2.set_xticks([0.0, 0.2, 0.4, 0.6, 0.8])
    ax2.set_ylim(-0.98, 3.55)
    ax2.set_xlabel("DiscoveryBench Hypothesis Match Score (HMS)")
    ax2.set_title("b  Accuracy (HMS), propagation & flagging", loc="left", fontweight="bold", pad=8, fontsize=8.4)

    fig.savefig(OUT_PNG, dpi=320)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved {OUT_PNG} ({OUT_PNG.stat().st_size:,} B) and {OUT_PDF} ({OUT_PDF.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
