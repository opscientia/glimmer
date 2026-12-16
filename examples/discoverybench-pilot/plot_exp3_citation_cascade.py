#!/usr/bin/env python3
"""
Clean, high-punch 3-panel Tufte figure for Experiment 3:
Multi-Generation Citation Cascade & Automated Error Purge (Gen 1 -> Gen 4)
across 3 real DiscoveryBench domains (Biology, Sociology, Economics; 144 live agent papers).

Physical double-column journal sizing (7.5 x 3.25 in), editable Type-42 PDF + 320-DPI PNG,
Okabe-Ito colorblind-safe palette, direct on-data labeling, zero chartjunk.
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "results" / "exp3_multigen_citation_cascade.json"
OUT_PNG = ROOT / "results" / "fig_exp3_multigen_citation_cascade.png"
OUT_PDF = ROOT / "results" / "fig_exp3_multigen_citation_cascade.pdf"

C_ARXIV = "#D55E00"   # Vermilion (AgentRxiv Static Preprints)
C_NAIVE = "#0072B2"   # Blue (1-Stage Naive AI Audit)
C_GLIM  = "#0F766E"   # Deep Teal (Glimmer Living Graph)
C_INK   = "#0F172A"


def main() -> None:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    s = data["summary"]
    gens = ["gen1", "gen2", "gen3", "gen4"]
    xs = np.array([1, 2, 3, 4])

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 7.6,
        "axes.titlesize": 8.4,
        "axes.labelsize": 7.6,
        "xtick.labelsize": 7.1,
        "ytick.labelsize": 7.1,
        "axes.linewidth": 0.72,
        "axes.edgecolor": "#334155",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#FFFFFF",
    })

    fig, axes = plt.subplots(
        1, 3, figsize=(7.6, 3.70), dpi=320,
        gridspec_kw={"wspace": 0.36, "left": 0.072, "right": 0.960, "top": 0.71, "bottom": 0.165},
    )

    fig.suptitle(
        "Multi-generation citation cascade: Glimmer purges errors without destroying valid science",
        fontsize=9.2, fontweight="bold", x=0.045, y=0.958, ha="left", color=C_INK,
    )
    fig.text(
        0.045, 0.895,
        "144 autonomous papers across 4 citation generations in Biology, Sociology & Economics · blind Claude Sonnet evaluation",
        fontsize=7.1, color="#475569", ha="left",
    )

    series_meta = [
        ("agentrxiv_static",     "AgentRxiv",     C_ARXIV, "s", "--"),
        ("audit_1stage_naive",   "1-Stage audit", C_NAIVE, "D", ":"),
        ("glimmer_living_graph", "Glimmer graph", C_GLIM,  "o", "-"),
    ]

    # =========================================================================
    # Panel a: False-Branch Error Survival (Gen 1 -> Gen 4)
    # =========================================================================
    ax = axes[0]
    ax.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    for key, lbl, col, mk, ls in series_meta:
        ys = [100.0 * s[key]["by_generation"][g]["false_branch_error_survival"] for g in gens]
        lw = 2.2 if key == "glimmer_living_graph" else 1.6
        ax.plot(xs, ys, color=col, ls=ls, marker=mk, ms=4.8, lw=lw, zorder=(6 if key == "glimmer_living_graph" else 4))

    ax.annotate("Error rebound\n(50% at Gen 4)", xy=(4, 50.0), xytext=(2.85, 67),
                ha="center", va="bottom", fontsize=6.4, fontweight="bold", color=C_ARXIV,
                arrowprops=dict(arrowstyle="->", color=C_ARXIV, lw=0.85, shrinkB=5))
    ax.text(4.14, 18.5, "17%", fontsize=6.6, fontweight="bold", color=C_NAIVE, va="center", ha="left")
    ax.text(4.14, 0.0, "0%\n(purged)", fontsize=6.5, fontweight="bold", color=C_GLIM, va="center", ha="left")

    ax.set_title("a  Contaminated error survival ↓", loc="left", fontweight="bold", pad=7)
    ax.set_xlabel("Citation generation")
    ax.set_ylabel("False-branch error survival (%)")
    ax.set_xticks(xs)
    ax.set_xticklabels(["G1\n(seed)", "G2", "G3", "G4\n(synth)"])
    ax.set_xlim(0.85, 4.72)
    ax.set_ylim(-6, 108)

    # =========================================================================
    # Panel b: Valid-Branch Preservation (Gen 1 -> Gen 4)
    # =========================================================================
    ax = axes[1]
    ax.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    for key, lbl, col, mk, ls in series_meta:
        ys = [100.0 * s[key]["by_generation"][g]["true_branch_preservation"] for g in gens]
        lw = 2.2 if key == "glimmer_living_graph" else 1.6
        ax.plot(xs, ys, color=col, ls=ls, marker=mk, ms=4.8, lw=lw, zorder=(6 if key == "glimmer_living_graph" else 4))

    ax.text(4.12, 100.0, "100%", fontsize=6.7, fontweight="bold", color=C_GLIM, va="center", ha="left")
    ax.text(4.12, 83.3, "83%", fontsize=6.6, fontweight="bold", color=C_ARXIV, va="center", ha="left")
    ax.annotate("False-alarm\ndamage (50%)", xy=(4, 50.0), xytext=(2.85, 22),
                ha="center", va="top", fontsize=6.4, fontweight="bold", color=C_NAIVE,
                arrowprops=dict(arrowstyle="->", color=C_NAIVE, lw=0.85, shrinkB=5))

    ax.set_title("b  Valid science preserved ↑", loc="left", fontweight="bold", pad=7)
    ax.set_xlabel("Citation generation")
    ax.set_ylabel("True-branch preservation (%)")
    ax.set_xticks(xs)
    ax.set_xticklabels(["G1\n(seed)", "G2", "G3", "G4\n(synth)"])
    ax.set_xlim(0.85, 4.72)
    ax.set_ylim(-6, 110)

    # =========================================================================
    # Panel c: Field-Level Accuracy (DiscoveryBench HMS, Gen 2 -> Gen 4)
    # =========================================================================
    ax = axes[2]
    ax.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    xs_d = np.array([2, 3, 4])
    for key, lbl, col, mk, ls in series_meta:
        ys = [s[key]["by_generation"][g]["mean_hms"] for g in ("gen2", "gen3", "gen4")]
        lw = 2.2 if key == "glimmer_living_graph" else 1.6
        ax.plot(xs_d, ys, color=col, ls=ls, marker=mk, ms=4.8, lw=lw, zorder=(6 if key == "glimmer_living_graph" else 4))

    ax.text(4.10, 0.554, "0.55\n(2× less ctx)", fontsize=6.4, fontweight="bold", color=C_GLIM, va="center", ha="left")
    ax.text(4.10, 0.445, "0.43", fontsize=6.4, fontweight="bold", color=C_ARXIV, va="center", ha="left")
    ax.text(4.10, 0.398, "0.41", fontsize=6.4, fontweight="bold", color=C_NAIVE, va="center", ha="left")

    ax.set_title("c  Overall accuracy (HMS) ↑", loc="left", fontweight="bold", pad=7)
    ax.set_xlabel("Downstream generation")
    ax.set_ylabel("DiscoveryBench HMS")
    ax.set_xticks(xs_d)
    ax.set_xticklabels(["G2", "G3", "G4\n(synth)"])
    ax.set_xlim(1.85, 4.82)
    ax.set_ylim(0.24, 0.72)

    # Clean single-row shared legend across top of panels
    handles = [
        plt.Line2D([0], [0], color=C_GLIM, lw=2.2, marker="o", ms=5, label="Glimmer living graph (2-stage + impact)"),
        plt.Line2D([0], [0], color=C_ARXIV, lw=1.6, ls="--", marker="s", ms=4.8, label="AgentRxiv static preprints"),
        plt.Line2D([0], [0], color=C_NAIVE, lw=1.6, ls=":", marker="D", ms=4.8, label="1-stage naive AI audit"),
    ]
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.51, 0.855),
               ncol=3, frameon=True, facecolor="#F8FAFC", edgecolor="#E2E8F0",
               fontsize=6.8, handlelength=1.9, columnspacing=1.2)

    fig.savefig(OUT_PNG, dpi=320)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved {OUT_PNG} ({OUT_PNG.stat().st_size:,} B) and {OUT_PDF} ({OUT_PDF.stat().st_size:,} B)")


if __name__ == "__main__":
    main()
