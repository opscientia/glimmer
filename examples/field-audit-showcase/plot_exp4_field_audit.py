#!/usr/bin/env python3
"""
Clean, publication-grade 2-panel Tufte figure for Option 2 / Experiment 4:
Live 500-Paper Cross-Field Literature Audit (Neuroimaging + Theoretical Astrophysics).

Double-column journal sizing (7.6 x 3.75 in), editable Type-42 PDF + 320-DPI PNG,
Okabe-Ito colorblind-safe palette, direct on-data labeling, zero chartjunk.
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "results" / "live_500paper_cross_field_audit.json"
OUT_PNG = ROOT / "results" / "fig_exp4_live_500paper_field_audit.png"
OUT_PDF = ROOT / "results" / "fig_exp4_live_500paper_field_audit.pdf"

C_NEURO = "#0072B2"   # Okabe-Ito Blue (Neuroimaging)
C_ASTRO = "#E69F00"   # Okabe-Ito Amber/Orange (Astrophysics)
C_CLEAR = "#0F766E"   # Deep Teal (False alarms cleared / valid science protected)
C_CONF  = "#D55E00"   # Okabe-Ito Vermilion (Confirmed substantive issues)
C_INK   = "#0F172A"
C_MUTED = "#475569"


def main() -> None:
    d = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    f_neuro = next(f for f in d["fields"] if f["field_slug"] == "neuroimaging-fmri")
    f_astro = next(f for f in d["fields"] if f["field_slug"] == "theoretical-astrophysics")

    def cite_sum(fdata, verdict):
        return sum(p["cited_by_count"] for p in fdata["audited_papers"] if p.get("tier2_verdict") == verdict)

    neuro_clear_cites = cite_sum(f_neuro, "false-alarm")
    neuro_conf_cites  = cite_sum(f_neuro, "confirmed-issue")
    astro_clear_cites = cite_sum(f_astro, "false-alarm")
    astro_conf_cites  = cite_sum(f_astro, "confirmed-issue")
    tot_clear_cites   = neuro_clear_cites + astro_clear_cites
    tot_conf_cites    = neuro_conf_cites + astro_conf_cites

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "font.size": 7.6,
        "axes.titlesize": 8.4,
        "axes.labelsize": 7.6,
        "xtick.labelsize": 7.1,
        "ytick.labelsize": 7.3,
        "axes.linewidth": 0.72,
        "axes.edgecolor": "#334155",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#FFFFFF",
    })

    fig, (ax1, ax2) = plt.subplots(
        1, 2, figsize=(7.6, 3.85), dpi=320,
        gridspec_kw={
            "width_ratios": [1.12, 1.0],
            "wspace": 0.42,
            "left": 0.175,
            "right": 0.965,
            "top": 0.72,
            "bottom": 0.24,
        },
    )

    fig.suptitle(
        "Live 500-paper cross-field audit: Tier-2 gate removes 74% of single-pass AI false alarms",
        fontsize=9.1, fontweight="bold", x=0.035, y=0.958, ha="left", color=C_INK,
    )
    fig.text(
        0.035, 0.896,
        f"{d['total_papers_audited_tier0']} published Crossref & arXiv papers across 2 fields · "
        f"{d['total_in_graph_citation_edges']} citation edges · {d['elapsed_sec']:.1f} s total · "
        f"Tier-1 spend ${f_neuro['tier1_cost_usd'] + f_astro['tier1_cost_usd']:.4f} · 9/9 doctor invariants",
        fontsize=7.0, color=C_MUTED, ha="left",
    )

    # =========================================================================
    # Panel a: 3-Tier Asymmetric Audit Funnel (paired horizontal bars, log x)
    # =========================================================================
    stages = [
        "Tier 0: Graph &\nmetadata audit",
        "Tier 1: High-impact\nanchor screen",
        "Tier 1: Naive flags\n(single-pass AI)",
        "Tier 2: Confirmed\nissues (+ open Qs)",
    ]
    neuro_vals = [
        f_neuro["papers_ingested"],
        f_neuro["tier1_screened"],
        f_neuro["tier1_flagged"],
        f_neuro["tier2_confirmed_issues"],
    ]
    astro_vals = [
        f_astro["papers_ingested"],
        f_astro["tier1_screened"],
        f_astro["tier1_flagged"],
        f_astro["tier2_confirmed_issues"],
    ]
    stage_notes = [
        "406 ms · $0.00",
        "$0.0085 total",
        "23 raw flags",
        "6 issues · 6 open Qs",
    ]

    y = np.arange(len(stages))[::-1]
    h = 0.32

    ax1.set_xscale("log")
    ax1.grid(True, axis="x", which="major", alpha=0.16, color="#64748B", lw=0.6)
    ax1.set_axisbelow(True)

    b1 = ax1.barh(y + h / 2, neuro_vals, height=h, color=C_NEURO, alpha=0.92, label="Neuroimaging (fMRI)")
    b2 = ax1.barh(y - h / 2, astro_vals, height=h, color=C_ASTRO, alpha=0.92, label="Theoretical Astrophysics")

    for yi, nv, av, note in zip(y, neuro_vals, astro_vals, stage_notes):
        ax1.text(nv * 1.13, yi + h / 2, f"{nv}", va="center", ha="left", fontsize=7.0, fontweight="bold", color=C_NEURO)
        ax1.text(av * 1.13, yi - h / 2, f"{av}", va="center", ha="left", fontsize=7.0, fontweight="bold", color="#B45309")
        # Right-aligned quiet stage annotation well clear of the 250-bar labels
        ax1.text(11500, yi, note, va="center", ha="right", fontsize=6.4, color=C_MUTED, style="italic")

    ax1.set_yticks(y)
    ax1.set_yticklabels(stages, fontsize=7.1, color=C_INK)
    ax1.set_xlim(1, 13000)
    ax1.set_xticks([1, 10, 100, 1000])
    ax1.set_xticklabels(["1", "10", "100", "1,000"])
    ax1.set_xlabel("Papers per field (log scale)", fontsize=7.4, color=C_INK, labelpad=4)
    ax1.set_title("a   3-Tier asymmetric audit funnel", loc="left", fontweight="bold", color=C_INK, pad=18)

    ax1.legend(
        loc="upper left", bbox_to_anchor=(0.0, 1.14), ncol=2, frameon=False,
        fontsize=6.9, handlelength=1.1, columnspacing=1.0,
    )

    # =========================================================================
    # Panel b: Tier-2 Burden-of-Proof Adjudication of the 23 Naive Tier-1 Flags
    # =========================================================================
    rows = [
        ("Neuroimaging\n(15 flags)", f_neuro["tier2_false_alarms_cleared"], f_neuro["tier2_confirmed_issues"], neuro_clear_cites, neuro_conf_cites),
        ("Astrophysics\n(8 flags)",  f_astro["tier2_false_alarms_cleared"], f_astro["tier2_confirmed_issues"], astro_clear_cites, astro_conf_cites),
        ("Combined\n(23 flags)",     d["total_tier2_false_alarms_cleared"], d["total_tier2_confirmed"], tot_clear_cites, tot_conf_cites),
    ]
    y2 = np.array([2.2, 1.1, 0.0])
    bar_h = 0.56

    ax2.grid(True, axis="x", alpha=0.16, color="#64748B", lw=0.6)
    ax2.set_axisbelow(True)

    for idx, (lbl, n_clear, n_conf, c_clear, c_conf) in enumerate(rows):
        tot = n_clear + n_conf
        p_clear = 100.0 * n_clear / tot
        p_conf  = 100.0 * n_conf / tot
        edge_lw = 1.1 if idx == 2 else 0.0
        edge_col = C_INK if idx == 2 else "none"

        ax2.barh(y2[idx], p_clear, height=bar_h, color=C_CLEAR, alpha=0.90, edgecolor=edge_col, linewidth=edge_lw)
        ax2.barh(y2[idx], p_conf, left=p_clear, height=bar_h, color=C_CONF, alpha=0.92, edgecolor=edge_col, linewidth=edge_lw)

        # Direct inside-bar labels
        ax2.text(
            p_clear / 2, y2[idx] + 0.07,
            f"{p_clear:.0f}% ({n_clear}/{tot})",
            va="center", ha="center", fontsize=7.3, fontweight="bold", color="#FFFFFF",
        )
        ax2.text(
            p_clear / 2, y2[idx] - 0.14,
            f"{c_clear:,} cites protected",
            va="center", ha="center", fontsize=6.2, color="#E2E8F0",
        )
        ax2.text(
            p_clear + p_conf / 2, y2[idx] + 0.07,
            f"{p_conf:.0f}% ({n_conf})",
            va="center", ha="center", fontsize=7.1, fontweight="bold", color="#FFFFFF",
        )
        ax2.text(
            p_clear + p_conf / 2, y2[idx] - 0.14,
            f"{c_conf} cites",
            va="center", ha="center", fontsize=6.1, color="#FFE4D6",
        )

    # Subtle separator above Combined
    ax2.axhline(0.55, color="#CBD5E1", lw=0.75, ls="--")

    ax2.set_yticks(y2)
    ax2.set_yticklabels([r[0] for r in rows], fontsize=7.2, color=C_INK)
    ax2.set_xlim(0, 100)
    ax2.set_xticks([0, 25, 50, 75, 100])
    ax2.set_xticklabels(["0%", "25%", "50%", "75%", "100%"])
    ax2.set_ylim(-0.55, 2.75)
    ax2.set_xlabel("Share of Tier-1 flags adjudicated by Tier-2 gate", fontsize=7.4, color=C_INK, labelpad=4)
    ax2.set_title("b   Tier-2 false-alarm suppression", loc="left", fontweight="bold", color=C_INK, pad=18)

    ax2.legend(
        handles=[
            Patch(facecolor=C_CLEAR, alpha=0.90, label="False alarm cleared"),
            Patch(facecolor=C_CONF, alpha=0.92, label="Confirmed issue"),
        ],
        loc="upper left", bbox_to_anchor=(0.0, 1.14), ncol=2, frameon=False,
        fontsize=6.9, handlelength=1.1, columnspacing=1.0,
    )

    # =========================================================================
    # Bottom concrete real-paper provenance strip (pixel-aligned, zero box junk)
    # =========================================================================
    fig.text(0.035, 0.068, "Cleared false alarm:", fontsize=6.6, fontweight="bold", color=C_CLEAR, ha="left")
    fig.text(
        0.185, 0.068,
        "Geerligs et al. (2017, HBM, 188 cites) — Tier-1 mistook the paper's own confound critique for a flaw; Tier-2 cleared it.",
        fontsize=6.6, color=C_INK, ha="left",
    )
    fig.text(0.035, 0.025, "Confirmed issue:", fontsize=6.6, fontweight="bold", color=C_CONF, ha="left")
    fig.text(
        0.185, 0.025,
        "Liu et al. (2021, Chin. Phys. C, 64 cites) — relies on ill-defined 4D EGB α/(D−4) limit; emitted open Horndeski control.",
        fontsize=6.6, color=C_INK, ha="left",
    )

    fig.savefig(OUT_PNG, dpi=320)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved:\n  {OUT_PNG}\n  {OUT_PDF}")


if __name__ == "__main__":
    main()
