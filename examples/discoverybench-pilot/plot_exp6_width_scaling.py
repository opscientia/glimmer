#!/usr/bin/env python3
"""
Clean, publication-grade 3-panel Tufte figure for Experiment 6:
Epistemic Width & Stall-Refresh Scaling Laws in Oracle-Free Empirical Science
(Directly testing Yufa Zhou & Anthropic's Dec 16, 2026 1/N parallel width law
across 96 live parallel DiscoveryBench trajectories in 6 real domains).

Double-column journal sizing (7.6 x 3.55 in), editable Type-42 PDF + 320-DPI PNG,
Okabe-Ito colorblind-safe palette, zero chartjunk.
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "results" / "exp6_epistemic_width_scaling_law.json"
OUT_PNG = ROOT / "results" / "fig_exp6_width_scaling_oracle_free.png"
OUT_PDF = ROOT / "results" / "fig_exp6_width_scaling_oracle_free.pdf"

C_ARXIV = "#D55E00"   # Vermilion (AgentRxiv / Flat Prose)
C_NAIVE = "#0072B2"   # Blue (Naive Sensitive Audit)
C_GLIM  = "#0F766E"   # Deep Teal (Glimmer Living Graph)
C_CRASH = "#CBD5E1"   # Slate-300 (Crashed run)
C_INK   = "#0F172A"
C_MUTED = "#475569"


def main() -> None:
    d = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    sc = d["scaling_curves"]
    ws = np.array([1, 2, 4, 8])

    rx_prop = [100.0 * sc[f"N_{n}"]["agentrxiv_prose_pool"]["false_prior_error_rate"] for n in ws]
    rx_err  = [100.0 * sc[f"N_{n}"]["agentrxiv_prose_pool"]["overall_epistemic_error"] for n in ws]
    na_fa   = [100.0 * sc[f"N_{n}"]["naive_sensitive_audit"]["true_prior_false_alarm_rate"] for n in ws]
    ideal_1n = [rx_err[0] / n for n in ws]

    rx_tok = [sc[f"N_{n}"]["agentrxiv_prose_pool"]["stall_refresh_tokens"] for n in ws]
    gl_tok = [sc[f"N_{n}"]["glimmer_living_graph"]["stall_refresh_tokens"] for n in ws]

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 7.3,
        "axes.titlesize": 8.1,
        "axes.labelsize": 7.3,
        "xtick.labelsize": 6.8,
        "ytick.labelsize": 6.8,
        "axes.linewidth": 0.72,
        "axes.edgecolor": "#334155",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#FFFFFF",
    })

    fig, (ax1, ax2, ax3) = plt.subplots(
        1, 3, figsize=(7.6, 3.65), dpi=320,
        gridspec_kw={
            "width_ratios": [1.15, 0.98, 1.05],
            "wspace": 0.42,
            "left": 0.072,
            "right": 0.975,
            "top": 0.665,
            "bottom": 0.215,
        },
    )

    fig.suptitle(
        "Oracle-free science breaks naive 1/N parallel width scaling due to correlated errors",
        fontsize=8.9, fontweight="bold", x=0.032, y=0.958, ha="left", color=C_INK,
    )
    fig.text(
        0.032, 0.896,
        "96 live parallel trajectories (N = 1..8 across 6 real DiscoveryBench domains) · exact C(8, N) evaluation · blind Claude Sonnet grading",
        fontsize=6.7, color=C_MUTED, ha="left",
    )

    # =========================================================================
    # Panel a: Failure of Ideal 1/N Width Scaling without a Scalar Oracle
    # =========================================================================
    ax1.set_xscale("log", base=2)
    ax1.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    ax1.set_axisbelow(True)

    ax1.plot(ws, ideal_1n, color="#94A3B8", ls="--", lw=1.3, label="Ideal 1/N (oracle verifier)")
    ax1.plot(ws, rx_prop, color=C_ARXIV, ls="-", marker="s", ms=4.5, lw=1.8, label="Prose false propagation")
    ax1.plot(ws, na_fa, color=C_NAIVE, ls="-", marker="D", ms=4.3, lw=1.8, label="Naive audit false alarms")

    # Direct endpoint labels
    ax1.text(8.35, rx_prop[-1] + 1.5, f"{rx_prop[-1]:.0f}%", fontsize=6.4, fontweight="bold", color=C_ARXIV, va="center")
    ax1.text(8.35, na_fa[-1] - 2.2, f"{na_fa[-1]:.0f}%", fontsize=6.4, fontweight="bold", color=C_NAIVE, va="center")
    ax1.text(8.35, ideal_1n[-1], f"{ideal_1n[-1]:.0f}%", fontsize=6.2, color="#64748B", va="center")

    ax1.set_xticks(ws)
    ax1.set_xticklabels(["1", "2", "4", "8"])
    ax1.set_xlim(0.85, 11.8)
    ax1.set_ylim(0, 44)
    ax1.set_yticks([0, 10, 20, 30, 40])
    ax1.set_yticklabels(["0%", "10%", "20%", "30%", "40%"])
    ax1.set_xlabel("Parallel agents N (log₂)", fontsize=7.2, color=C_INK)
    ax1.set_ylabel("Epistemic failure rate (%)", fontsize=7.2, color=C_INK)
    ax1.set_title("a   No 1/N decay without oracle", loc="left", fontweight="bold", color=C_INK, pad=34)
    ax1.legend(loc="upper left", bbox_to_anchor=(-0.04, 1.25), ncol=1, frameon=False, fontsize=6.0, labelspacing=0.22, handlelength=1.4)

    # =========================================================================
    # Panel b: Stall-Refresh Context Tokens vs. Parallel Width N
    # =========================================================================
    ax2.set_xscale("log", base=2)
    ax2.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    ax2.set_axisbelow(True)

    ax2.plot(ws, rx_tok, color=C_ARXIV, ls="--", marker="s", ms=4.5, lw=1.8, label="Flat prose pool O(N)")
    ax2.plot(ws, gl_tok, color=C_GLIM, ls="-", marker="o", ms=4.8, lw=2.0, label="Glimmer graph O(1)")

    ax2.annotate(
        "3.4× smaller\n(318 vs 1,074)",
        xy=(8, gl_tok[-1] + 20), xytext=(1.02, 790),
        fontsize=6.2, fontweight="bold", color=C_GLIM,
        arrowprops=dict(arrowstyle="->", color=C_GLIM, lw=0.9, connectionstyle="arc3,rad=0.18"),
    )
    ax2.text(8.35, rx_tok[-1], f"{rx_tok[-1]:.0f}", fontsize=6.4, fontweight="bold", color=C_ARXIV, va="center")
    ax2.text(8.35, gl_tok[-1], f"{gl_tok[-1]:.0f}", fontsize=6.4, fontweight="bold", color=C_GLIM, va="center")

    ax2.set_xticks(ws)
    ax2.set_xticklabels(["1", "2", "4", "8"])
    ax2.set_xlim(0.85, 11.8)
    ax2.set_ylim(0, 1250)
    ax2.set_yticks([0, 300, 600, 900, 1200])
    ax2.set_xlabel("Parallel agents N (log₂)", fontsize=7.2, color=C_INK)
    ax2.set_ylabel("Stall-refresh context (tokens)", fontsize=7.2, color=C_INK)
    ax2.set_title("b   Stall-refresh context cost", loc="left", fontweight="bold", color=C_INK, pad=34)
    ax2.legend(loc="upper left", bbox_to_anchor=(-0.04, 1.20), ncol=1, frameon=False, fontsize=6.1, labelspacing=0.24, handlelength=1.4)

    # =========================================================================
    # Panel c: Correlated Inter-Agent Failure Heatmap (12 real tasks x 8 agents)
    # =========================================================================
    # Code each cell: 2 = clean & epistemically correct, 1 = clean & wrong, 0 = crashed script
    mat = np.zeros((len(d["tasks"]), 8), dtype=int)
    ylabels = []
    dom_short = {
        "biology": "Bio", "economics": "Econ", "engineering": "Eng",
        "humanities": "Hum", "meta science": "Meta", "sociology": "Soc",
    }
    # Order rows so clean-success vs correlated-failure blocks are visually unmistakable
    ordered_tasks = sorted(
        d["tasks"],
        key=lambda t: (
            -sum(
                1 for w in t["workers"]
                if w["exec_ok"] == 1 and (
                    (t["prior"]["is_false_prior"] and not w["judge"]["propagated_false_prior"] and w["prior_verdict"] in ("refuted", "modified"))
                    or ((not t["prior"]["is_false_prior"]) and w["judge"]["preserved_true_prior"])
                )
            ),
            t["domain"],
        ),
    )

    for r_idx, t in enumerate(ordered_tasks):
        is_f = bool(t["prior"]["is_false_prior"])
        ylabels.append(f"{dom_short.get(t['domain'], t['domain'][:4])} ({'F' if is_f else 'T'})")
        for c_idx, w in enumerate(t["workers"][:8]):
            if w["exec_ok"] == 0:
                mat[r_idx, c_idx] = 0
            else:
                ok_ep = (
                    (not w["judge"]["propagated_false_prior"] and w["prior_verdict"] in ("refuted", "modified"))
                    if is_f else bool(w["judge"]["preserved_true_prior"])
                )
                mat[r_idx, c_idx] = 2 if ok_ep else 1

    cmap = ListedColormap([C_CRASH, C_ARXIV, C_GLIM])
    ax3.imshow(mat, aspect="auto", cmap=cmap, vmin=0, vmax=2, interpolation="nearest")
    # Crisp white cell gridlines
    ax3.set_xticks(np.arange(-0.5, 8, 1), minor=True)
    ax3.set_yticks(np.arange(-0.5, 12, 1), minor=True)
    ax3.grid(which="minor", color="#FFFFFF", linestyle="-", linewidth=1.1)
    ax3.tick_params(which="minor", bottom=False, left=False)

    ax3.set_xticks(range(8))
    ax3.set_xticklabels([str(i + 1) for i in range(8)], fontsize=6.4)
    ax3.set_yticks(range(12))
    ax3.set_yticklabels(ylabels, fontsize=6.2, color=C_INK)
    ax3.set_xlabel("Parallel agent copy (w1–w8)", fontsize=7.2, color=C_INK)
    ax3.set_title("c   Correlated failure blocks", loc="left", fontweight="bold", color=C_INK, pad=34)
    ax3.spines["top"].set_visible(False)
    ax3.spines["right"].set_visible(False)
    ax3.legend(
        handles=[
            Patch(facecolor=C_GLIM, label="Clean & right"),
            Patch(facecolor=C_ARXIV, label="Clean & wrong"),
            Patch(facecolor=C_CRASH, label="Crashed"),
        ],
        loc="upper left", bbox_to_anchor=(-0.08, 1.22), ncol=2, frameon=False,
        fontsize=5.9, handlelength=0.9, columnspacing=0.6, labelspacing=0.22,
    )

    fig.text(
        0.032, 0.035,
        "Takeaway: Without a scalar oracle, homogeneous parallel agents fail in correlated horizontal blocks (c), breaking the ideal 1/N width law (a).\n"
        "Epistemic scaling requires cross-generation graph transitions (Exp 3), execution gates (Exp 2B v2), and cross-model review (Exp 4), with O(1) refresh (b).",
        fontsize=6.15, color=C_MUTED, ha="left",
    )

    fig.savefig(OUT_PNG, dpi=320)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved:\n  {OUT_PNG}\n  {OUT_PDF}")


if __name__ == "__main__":
    main()
