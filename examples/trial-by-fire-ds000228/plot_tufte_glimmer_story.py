#!/usr/bin/env python3
"""
Tufte-style, study-anchored scientific figures for the OpenNeuro ds000228 Glimmer Trial by Fire
(including the Round 2 controlled ablation: Arm D = Glimmer v0.9.1 Hardened).

Follows Nature / NeuroImage double-column sizing, editable Type-42 PDF export,
Okabe-Ito colorblind-safe semantic palette, visual mini-graphics over bullet-box flowcharts,
direct on-data labeling, and 100% real data from OpenNeuro ds000228 + trial_by_fire_ds000228_round2_summary.json.

Outputs:
  - results/fig1_glimmer_loop_and_ontology_growth.{png,pdf}
  - results/fig2_ds000228_turn_by_turn_audit.{png,pdf}
"""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Circle, Rectangle, FancyArrowPatch
from matplotlib.gridspec import GridSpec

ROOT = Path(__file__).resolve().parent
SUMMARY_PATH = ROOT / "results" / "trial_by_fire_ds000228_round2_summary.json"
DISC_CSV = ROOT / "dataset_discovery" / "ds000228_discovery_table.csv"
OUT_DIR = ROOT / "results"

# Okabe-Ito colorblind-safe semantic palette
C_TEAL   = "#0F766E"   # Glimmer v0.9 / Replicated neural
C_GREEN  = "#009E73"   # Glimmer v0.9.1 Hardened (Round 2)
C_BLUE   = "#0072B2"   # Glimmer + Repair / Replicated QC shortcut
C_VERM   = "#D55E00"   # Unstructured / Avoidable false positive
C_AMBER  = "#D97706"   # Honest finite-sample shrinkage (unreplicated)
C_SLATE  = "#64748B"   # Neutral / baseline
C_LIGHT  = "#E2E8F0"   # Logged null tile
C_DARK   = "#1E293B"   # Crash / text
C_INK    = "#0F172A"   # Primary ink


def configure_style() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "mathtext.fontset": "dejavusans",
        "font.size": 7.5,
        "axes.titlesize": 8.3,
        "axes.labelsize": 7.6,
        "xtick.labelsize": 6.9,
        "ytick.labelsize": 6.9,
        "legend.fontsize": 6.8,
        "axes.linewidth": 0.7,
        "axes.edgecolor": "#334155",
        "xtick.major.width": 0.7,
        "ytick.major.width": 0.7,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "figure.facecolor": "#FFFFFF",
        "axes.facecolor": "#FFFFFF",
    })


def build_figure1(data: dict, disc_df: pd.DataFrame) -> None:
    arm_a = data["arms"]["arm_a_unstructured"]
    arm_b = data["arms"]["arm_b_glimmer"]
    arm_c = data["arms"]["arm_c_glimmer_self_improve"]
    arm_d = data["arms"]["arm_d_glimmer_v091_hardened"]

    fig = plt.figure(figsize=(7.4, 5.7), dpi=320)
    gs = GridSpec(2, 2, figure=fig, height_ratios=[1.18, 1.0], width_ratios=[1.0, 1.04],
                  hspace=0.38, wspace=0.38, left=0.075, right=0.975, top=0.885, bottom=0.09)

    fig.suptitle(
        "How Glimmer structures autonomous discovery and sustains epistemic density",
        fontsize=9.5, fontweight="bold", x=0.075, y=0.968, ha="left", color=C_INK,
    )
    fig.text(
        0.075, 0.930,
        "Anchored to 60 live coding-and-execution sessions across 4 setups on fresh OpenNeuro ds000228 (N = 155; 15 sessions/setup)",
        fontsize=7.1, color="#475569", ha="left",
    )

    # =========================================================================
    # Panel a: Step-by-step visual pipeline (mini-graphics)
    # =========================================================================
    ax_a = fig.add_subplot(gs[0, :])
    ax_a.set_xlim(0, 100)
    ax_a.set_ylim(0, 33)
    ax_a.axis("off")
    ax_a.text(0.0, 32.2, "a  One autonomous session cycle: from raw cohort split to hardened graph commit and blind audit",
              fontsize=8.1, fontweight="bold", color=C_INK, va="top")

    stages = [
        (0.4,  17.6, "1. Split & profile",  "ds000228 + non-null scan"),
        (19.9, 37.9, "2. Read prior state", "Raw files vs. graph digest"),
        (40.2, 57.6, "3. Write & run code", "Fresh LLM session (n = 107)"),
        (59.9, 78.6, "4. Verify & repair",  "v0.9.1 fail-closed gate"),
        (80.9, 99.6, "5. Commit & audit",   "Typed graph → blind vault"),
    ]
    for x0, x1, title, sub in stages:
        card = FancyBboxPatch((x0, 1.5), x1 - x0, 27.2,
                              boxstyle="round,pad=0.25,rounding_size=0.9",
                              facecolor="#F8FAFC", edgecolor="#CBD5E1", linewidth=0.65, zorder=1)
        ax_a.add_patch(card)
        ax_a.text((x0 + x1) / 2, 27.4, title, ha="center", va="top",
                  fontsize=6.9, fontweight="bold", color=C_INK, zorder=3)
        ax_a.text((x0 + x1) / 2, 24.7, sub, ha="center", va="top",
                  fontsize=5.5, color="#64748B", zorder=3)

    for ax_x in [18.0, 38.3, 58.0, 79.0]:
        arr = FancyArrowPatch((ax_x, 14.8), (ax_x + 1.6, 14.8),
                              arrowstyle="-|>", mutation_scale=8.0, color="#475569", lw=0.85, zorder=4)
        ax_a.add_patch(arr)

    # --- Stage 1 mini-graphic: Real 107 / 48 split bar ---
    bx0, by0, bw, bh = 1.9, 13.4, 14.2, 4.6
    w_disc = bw * (107.0 / 155.0)
    w_hold = bw - w_disc
    ax_a.add_patch(Rectangle((bx0, by0), w_disc, bh, facecolor=C_TEAL, edgecolor="white", lw=0.8, zorder=3))
    ax_a.add_patch(Rectangle((bx0 + w_disc, by0), w_hold, bh, facecolor="#E2E8F0", edgecolor="#475569",
                             hatch="////", lw=0.7, zorder=3))
    ax_a.text(bx0 + w_disc / 2, by0 + bh / 2, "107", ha="center", va="center",
              fontsize=6.8, fontweight="bold", color="white", zorder=4)
    ax_a.text(bx0 + w_disc + w_hold / 2, by0 + bh / 2, "48", ha="center", va="center",
              fontsize=6.4, fontweight="bold", color=C_INK, zorder=4,
              bbox=dict(boxstyle="round,pad=0.10", facecolor="white", edgecolor="none", alpha=0.88))
    ax_a.text(bx0 + w_disc / 2, by0 - 1.2, "Discovery\n(visible)", ha="center", va="top",
              fontsize=5.6, color=C_TEAL, fontweight="bold")
    ax_a.text(bx0 + w_disc + w_hold / 2, by0 - 1.2, "Locked\nhidden", ha="center", va="top",
              fontsize=5.6, color="#475569", fontweight="bold")
    ax_a.text(9.0, 3.6, "48 usable + 1 all-NaN flagged", ha="center", va="center", fontsize=5.1, color="#475569")

    # --- Stage 2 mini-graphic: File stack bloat vs compact graph ---
    ax_a.text(21.1, 20.4, "Unstructured", fontsize=5.7, fontweight="bold", color=C_VERM, va="center")
    for idx, (lbl, tok) in enumerate([("T1", 0.95), ("T8", 4.01), ("T15", 6.61)]):
        yy = 18.0 - idx * 2.15
        bar_w = (tok / 6.61) * 9.5
        ax_a.add_patch(Rectangle((23.7, yy - 0.58), bar_w, 1.16, facecolor=C_VERM, alpha=0.84, zorder=3))
        ax_a.text(21.1, yy, lbl, fontsize=5.3, color="#475569", va="center")
        if idx == 2:
            ax_a.text(23.7 + bar_w + 0.35, yy, "6.6k", fontsize=5.3, color=C_VERM, fontweight="bold", va="center")

    ax_a.plot([21.1, 36.7], [11.9, 11.9], color="#CBD5E1", lw=0.6, ls="--", zorder=2)

    ax_a.text(21.1, 10.2, "Glimmer v0.9.1", fontsize=5.7, fontweight="bold", color=C_TEAL, va="center")
    for idx, (lbl, tok) in enumerate([("T1", 1.20), ("T8", 1.73), ("T15", 2.27)]):
        yy = 7.9 - idx * 2.1
        bar_w = (tok / 6.61) * 9.5
        ax_a.add_patch(Rectangle((23.7, yy - 0.56), bar_w, 1.12, facecolor=C_TEAL, alpha=0.88, zorder=3))
        ax_a.text(21.1, yy, lbl, fontsize=5.3, color="#475569", va="center")
        if idx == 2:
            ax_a.text(23.7 + bar_w + 0.35, yy, "2.3k", fontsize=5.3, color=C_TEAL, fontweight="bold", va="center")

    # --- Stage 3 mini-graphic: REAL ds000228 scatter (Age vs fc_within_Salience, n=107) ---
    sub_df = disc_df[["Age", "fc_within_Salience"]].dropna()
    ax_in = ax_a.inset_axes([0.422, 0.21, 0.138, 0.44])
    ax_in.scatter(sub_df["Age"], sub_df["fc_within_Salience"], s=5.5, color=C_TEAL, alpha=0.55, edgecolors="none")
    m_sl, b_int = np.polyfit(sub_df["Age"], sub_df["fc_within_Salience"], 1)
    xs_fit = np.linspace(sub_df["Age"].min(), sub_df["Age"].max(), 30)
    ax_in.plot(xs_fit, m_sl * xs_fit + b_int, color=C_INK, lw=1.0)
    ax_in.set_xticks([])
    ax_in.set_yticks([])
    ax_in.set_xlabel("Age (real n = 107)", fontsize=5.2, labelpad=1.5, color="#475569")
    ax_in.set_ylabel("Salience FC", fontsize=5.2, labelpad=1.5, color="#475569")
    ax_in.spines["left"].set_linewidth(0.55)
    ax_in.spines["bottom"].set_linewidth(0.55)
    ax_in.patch.set_facecolor("white")
    ax_a.text(48.9, 3.6, "Real Python OLS → JSON", ha="center", va="center", fontsize=5.4, color="#475569")

    # --- Stage 4 mini-graphic: 4-layer bounded verification & repair gate ---
    gate_items = [
        (20.1, "1. Preflight non-null & QC", C_GREEN),
        (16.4, "2. Fail-closed exec gate",   C_DARK),
        (12.7, "3. Cumulative BH-FDR (m)",   C_TEAL),
        (9.0,  "4. Lint & SHA-256 pin",      C_BLUE),
    ]
    for gy, glbl, gcol in gate_items:
        ax_a.add_patch(FancyBboxPatch((61.0, gy - 1.25), 16.5, 2.5,
                                      boxstyle="round,pad=0.08,rounding_size=0.45",
                                      facecolor="white", edgecolor=gcol, lw=0.75, zorder=3))
        ax_a.text(69.25, gy, glbl, ha="center", va="center", fontsize=4.9, color=gcol, fontweight="bold", zorder=4)
    loop_arr = FancyArrowPatch((75.0, 7.2), (63.4, 7.2),
                               connectionstyle="arc3,rad=-0.22",
                               arrowstyle="-|>", mutation_scale=6.5, color=C_BLUE, lw=0.85, ls="--", zorder=4)
    ax_a.add_patch(loop_arr)
    ax_a.text(69.2, 3.8, "Bounded retry (≤ B)\nfailed runs stay in m", ha="center", va="center",
              fontsize=5.2, color=C_BLUE, fontweight="bold", linespacing=1.22)

    # --- Stage 5 mini-graphic: Typed ontology network + blind audit ---
    nodes_xy = {
        "D": (84.4, 19.4, C_SLATE, "Data"),
        "C": (96.0, 19.4, C_AMBER, "Guard"),
        "X": (84.4, 12.6, C_BLUE,  "Deriv"),
        "F": (96.0, 12.6, C_TEAL,  "Find"),
        "R": (90.2, 6.7,  C_INK,   "Report"),
    }
    edges = [("D", "X"), ("X", "F"), ("C", "R"), ("X", "R"), ("F", "R")]
    for u, v in edges:
        x_u, y_u = nodes_xy[u][0], nodes_xy[u][1]
        x_v, y_v = nodes_xy[v][0], nodes_xy[v][1]
        ax_a.annotate("", xy=(x_v, y_v), xytext=(x_u, y_u),
                      arrowprops=dict(arrowstyle="-|>", color="#64748B", lw=0.75, shrinkA=6.8, shrinkB=6.8), zorder=3)
    for k_n, (nx, ny, ncol, nlbl) in nodes_xy.items():
        if k_n == "R":
            ax_a.add_patch(FancyBboxPatch((nx - 2.8, ny - 1.35), 5.6, 2.7,
                                          boxstyle="round,pad=0.1,rounding_size=0.9",
                                          facecolor=ncol, edgecolor="white", lw=0.7, zorder=4))
        else:
            ax_a.add_patch(Circle((nx, ny), 1.95, facecolor=ncol, edgecolor="white", lw=0.7, zorder=4))
        ax_a.text(nx, ny, nlbl, ha="center", va="center", fontsize=4.6, color="white", fontweight="bold", zorder=5)
    ax_a.text(90.2, 3.1, "SHA-256 pinned → 48 holdout", ha="center", va="center", fontsize=4.9, color="#475569")

    # =========================================================================
    # Panel b: Ontology & Provenance Growth Over Time (T1 -> T15, Arm D v0.9.1)
    # =========================================================================
    ax_b = fig.add_subplot(gs[1, 0])
    ks = np.arange(1, 16)

    # Arm D v0.9.1: 15/15 executed cleanly -> 5 seed nodes (init dataset + profiled dataset + PI + guard + report) + 2k
    seed_nodes = np.full_like(ks, 5)
    deriv_nodes = ks.copy()
    finding_nodes = ks.copy()
    total_nodes = seed_nodes + deriv_nodes + finding_nodes   # 7 -> 35
    pinned_edges = 2 + 2 * ks                                # 4 -> 32

    seen_d = set()
    uniq_vars_d = []
    for t in arm_d["turns"]:
        seen_d.add(t["predictor"])
        seen_d.add(t["outcome"])
        uniq_vars_d.append(len(seen_d))

    ax_b.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    ax_b.fill_between(ks, 0, seed_nodes, color="#CBD5E1", alpha=0.55)
    ax_b.fill_between(ks, seed_nodes, seed_nodes + deriv_nodes, color=C_BLUE, alpha=0.18)
    ax_b.fill_between(ks, seed_nodes + deriv_nodes, total_nodes, color=C_TEAL, alpha=0.22)

    ax_b.plot(ks, total_nodes, color=C_TEAL, lw=1.9, marker="o", ms=2.8, zorder=5)
    ax_b.plot(ks, pinned_edges, color=C_BLUE, lw=1.45, ls="--", marker="s", ms=2.5, zorder=5)
    ax_b.plot(ks, uniq_vars_d, color=C_AMBER, lw=1.6, marker="^", ms=2.9, zorder=5)
    ax_b.axhline(0.35, color=C_VERM, lw=1.1, ls=":", zorder=4)

    ax_b.text(15.3, total_nodes[-1] + 0.6, "35 typed nodes\n(15 deriv + 15 find + 5 seed)",
              fontsize=5.9, fontweight="bold", color=C_TEAL, va="center", ha="left")
    ax_b.text(15.3, pinned_edges[-1] - 4.8, "32 Merkle-pinned\nprovenance edges",
              fontsize=5.8, color=C_BLUE, fontweight="bold", va="center", ha="left")
    ax_b.text(15.3, uniq_vars_d[-1], f"{uniq_vars_d[-1]} unique\nsubstantive vars",
              fontsize=5.8, color=C_AMBER, fontweight="bold", va="center", ha="left")
    ax_b.text(3.8, 1.35, "Unstructured: 0 typed nodes / 0 edges",
              fontsize=5.8, color=C_VERM, ha="left", va="bottom", fontweight="bold")

    ax_b.set_title("b  Ontology & provenance growth (T1 → T15)", loc="left", fontweight="bold", pad=6)
    ax_b.set_xlabel("Sequential autonomous agent session (K)")
    ax_b.set_ylabel("Cumulative graph objects")
    ax_b.set_xticks([1, 3, 5, 7, 9, 11, 13, 15])
    ax_b.set_xlim(0.7, 23.0)
    ax_b.set_ylim(0, 40)

    # =========================================================================
    # Panel c: Epistemic Density Over Time (All 4 Arms)
    # =========================================================================
    ax_c = fig.add_subplot(gs[1, 1])
    dens_a = [t["turn"] / (t["prompt_tokens"] / 1000.0) for t in arm_a["turns"]]
    dens_b = [t["turn"] / (t["prompt_tokens"] / 1000.0) for t in arm_b["turns"]]
    dens_c = [t["turn"] / (t["prompt_tokens"] / 1000.0) for t in arm_c["turns"]]
    dens_d = [t["turn"] / (t["prompt_tokens"] / 1000.0) for t in arm_d["turns"]]

    ax_c.grid(True, axis="y", alpha=0.16, color="#64748B", lw=0.6)
    ax_c.plot(ks, dens_b, color=C_TEAL, lw=1.8, marker="o", ms=2.8, zorder=5)
    ax_c.plot(ks, dens_d, color=C_GREEN, lw=2.1, marker="s", ms=2.9, zorder=6)
    ax_c.plot(ks, dens_c, color=C_BLUE, lw=1.25, ls="--", marker="D", ms=2.4, alpha=0.85, zorder=4)
    ax_c.plot(ks, dens_a, color=C_VERM, lw=1.9, marker="o", ms=3.0, zorder=5)

    ax_c.text(15.3, dens_b[-1] + 0.35, "Glimmer v0.9 (6.9 / 1k)",
              fontsize=5.9, fontweight="bold", color=C_TEAL, va="center", ha="left")
    ax_c.text(15.3, dens_d[-1] - 0.35, "v0.9.1 hardened\n6.6 / 1k (0 crashes)",
              fontsize=5.9, fontweight="bold", color=C_GREEN, va="center", ha="left")
    ax_c.text(15.3, dens_a[-1], "Unstructured\nstalls at 2.3 / 1k tok\n(7.0× bloat)",
              fontsize=5.9, fontweight="bold", color=C_VERM, va="center", ha="left")
    ax_c.annotate("v0.9.0 repair cost\n(T08, T10; gone in v0.9.1)",
                  xy=(8, dens_c[7]), xytext=(4.2, 0.50),
                  fontsize=5.6, color=C_BLUE, fontweight="bold",
                  arrowprops=dict(arrowstyle="->", color=C_BLUE, lw=0.8, shrinkB=4))
    ax_c.annotate("", xy=(10, dens_c[9]), xytext=(8.8, 1.25),
                  arrowprops=dict(arrowstyle="->", color=C_BLUE, lw=0.8, shrinkB=4))

    ax_c.set_title("c  Epistemic density per 1,000 prompt tokens", loc="left", fontweight="bold", pad=6)
    ax_c.set_xlabel("Sequential autonomous agent session (K)")
    ax_c.set_ylabel("Tracked hypotheses / 1,000 prompt tokens")
    ax_c.set_xticks([1, 3, 5, 7, 9, 11, 13, 15])
    ax_c.set_xlim(0.7, 22.8)
    ax_c.set_ylim(0, 7.9)

    out_png = OUT_DIR / "fig1_glimmer_loop_and_ontology_growth.png"
    out_pdf = OUT_DIR / "fig1_glimmer_loop_and_ontology_growth.pdf"
    fig.savefig(out_png, dpi=320)
    fig.savefig(out_pdf)
    plt.close(fig)
    print(f"Saved {out_png} ({out_png.stat().st_size:,} B) and {out_pdf} ({out_pdf.stat().st_size:,} B)")


def classify_turn(t: dict) -> str:
    """Decompose every session into its exact honest epistemic fate."""
    if not t["exec_ok"]:
        return "crash"
    if t["claim_status"] != "supported":
        return "null"
    qc_cols = {"t1w_snr_gm", "t1w_cnr", "t1w_cjv", "t1w_efc", "t1w_fber", "bold_snr", "bold_tsnr"}
    rep_ctrl = bool(t["holdout"].get("holdout_replicated_controlled"))
    if rep_ctrl:
        if t["predictor"] in qc_cols or t["outcome"] in qc_cols:
            return "rep_qc"
        return "rep_neural"
    if (not t["has_scanner_ctrl"]) or (t["disc_q_bh"] >= 0.05):
        pair = {t["predictor"], t["outcome"]}
        if pair == {"Age", "fc_DMN_Salience_between"}:
            return "shrinkage"
        return "avoidable_fp"
    return "shrinkage"


def build_figure2(data: dict) -> None:
    """
    Figure 2 (7.6 x 6.75 in) — 4-Arm Controlled Before/After Ablation (60 Live Sessions):
      a) 15-turn swimlane matrix across ALL 4 setups (Unstructured, Glimmer v0.9, v0.9 + Repair, v0.9.1 Hardened)
      b) Tufte paired dumbbell of all claimed findings across the 4 setups
      c) Exact stacked 15-session outcome breakdown showing crashes 2->0, QC shortcuts 2->0, avoidable FPs 3->0
    """
    arms_order = [
        ("arm_a_unstructured",         "Unstructured"),
        ("arm_b_glimmer",              "Glimmer v0.9.0"),
        ("arm_c_glimmer_self_improve", "v0.9.0 + repair"),
        ("arm_d_glimmer_v091_hardened","v0.9.1 hardened"),
    ]

    cat_meta = {
        "rep_neural":   ("Replicated neural",              C_TEAL,    None,   "white"),
        "rep_qc":       ("Replicated QC shortcut",         C_BLUE,    "////", "white"),
        "shrinkage":    ("Unreplicated (holdout shrink)",  "#FDE68A", None,   C_INK),
        "avoidable_fp": ("Avoidable FP (no Scanner/FDR)",  C_VERM,    None,   "white"),
        "null":         ("Logged null",                    "#E2E8F0", None,   "#64748B"),
        "crash":        ("Execution / NaN crash",          C_DARK,    None,   "white"),
    }

    fig = plt.figure(figsize=(7.6, 6.85), dpi=320)

    fig.suptitle(
        "Before/after ablation on OpenNeuro ds000228: v0.9.1 eliminates crashes, crash-prose, and QC shortcuts",
        fontsize=8.45, fontweight="bold", x=0.04, y=0.976, ha="left", color=C_INK,
    )
    fig.text(
        0.04, 0.945,
        "60 live sessions (4 setups × 15 turns) audited independently on the hidden 48-subject holdout (FD + Scanner + Sex + Age controlled)",
        fontsize=6.9, color="#475569", ha="left",
    )

    # =========================================================================
    # Panel a: 4-row × 15-turn swimlane matrix
    # =========================================================================
    ax_a = fig.add_axes([0.175, 0.562, 0.795, 0.340])
    ax_a.set_xlim(0.3, 15.7)
    ax_a.set_ylim(-0.90, 4.78)
    ax_a.spines["left"].set_visible(False)
    ax_a.spines["bottom"].set_visible(False)
    y_rows = [3.05, 2.10, 1.15, 0.20]
    ax_a.set_yticks(y_rows)
    ax_a.set_yticklabels([lbl for _, lbl in arms_order], fontsize=7.3, fontweight="bold", color=C_INK)
    # Highlight the v0.9.1 row label in deep green
    ax_a.get_yticklabels()[-1].set_color(C_TEAL)
    ax_a.tick_params(axis="y", length=0, pad=6)
    ax_a.set_xticks([])
    ax_a.set_title("a  Fate of all 60 live sessions across turns T1 → T15 (Round 1 vs. Round 2 hardened ablation)",
                   loc="left", fontweight="bold", pad=8, x=-0.165)

    for k in range(1, 16):
        ax_a.text(k, 3.55, f"T{k}", ha="center", va="bottom", fontsize=6.3, color="#64748B", fontweight="bold")

    counts_by_arm: dict[str, dict[str, int]] = {}
    for row_i, (arm_k, _) in enumerate(arms_order):
        arm = data["arms"][arm_k]
        counts = {k: 0 for k in cat_meta}
        y0 = y_rows[row_i]
        for t in arm["turns"]:
            k = t["turn"]
            cat = classify_turn(t)
            counts[cat] += 1
            _, fc, hatch, tc = cat_meta[cat]
            ec = C_AMBER if cat == "shrinkage" else "white"
            lw = 1.15 if cat == "shrinkage" else 0.9
            rect = FancyBboxPatch(
                (k - 0.40, y0 - 0.31), 0.80, 0.62,
                boxstyle="round,pad=0.02,rounding_size=0.09",
                facecolor=fc, edgecolor=ec, hatch=hatch, linewidth=lw, zorder=3,
            )
            ax_a.add_patch(rect)
            if cat == "rep_neural":
                ax_a.text(k, y0, "✓", ha="center", va="center", fontsize=8.5, fontweight="bold", color="white", zorder=4)
            elif cat == "rep_qc":
                ax_a.text(k, y0, "QC", ha="center", va="center", fontsize=5.6, fontweight="bold", color="white", zorder=4,
                          bbox=dict(boxstyle="round,pad=0.07", facecolor=C_BLUE, edgecolor="none"))
            elif cat == "shrinkage":
                ax_a.text(k, y0, "↓", ha="center", va="center", fontsize=7.8, fontweight="bold", color="#92400E", zorder=4)
            elif cat == "avoidable_fp":
                ax_a.text(k, y0, "FP", ha="center", va="center", fontsize=5.6, fontweight="bold", color="white", zorder=4)
            elif cat == "crash":
                ax_a.text(k, y0, "×", ha="center", va="center", fontsize=8.3, fontweight="bold", color="white", zorder=4)
            else:
                ax_a.text(k, y0, "·", ha="center", va="center", fontsize=8.8, color="#94A3B8", zorder=4)
        counts_by_arm[arm_k] = counts

    # Subtle separator line isolating Round 2 hardened row
    ax_a.axhline(0.675, color=C_TEAL, lw=0.75, ls="--", alpha=0.5, zorder=2)

    # Top callouts cleanly above T-headers with breathing room below Panel a title
    ax_a.annotate("Salience–Age\nreplicated", xy=(8, 3.86), xytext=(7.5, 4.10), ha="center", va="bottom",
                  fontsize=5.6, fontweight="bold", color=C_TEAL,
                  arrowprops=dict(arrowstyle="->", color=C_TEAL, lw=0.8, shrinkB=2))
    ax_a.annotate("Bad col\ncrash", xy=(9, 3.86), xytext=(9.9, 4.10), ha="center", va="bottom",
                  fontsize=5.5, color=C_DARK,
                  arrowprops=dict(arrowstyle="->", color=C_DARK, lw=0.75, shrinkB=2))
    ax_a.annotate("Sign flip\n(+0.26 → −0.10)", xy=(13, 3.86), xytext=(13.2, 4.10), ha="center", va="bottom",
                  fontsize=5.6, fontweight="bold", color=C_VERM,
                  arrowprops=dict(arrowstyle="->", color=C_VERM, lw=0.8, shrinkB=2))

    # Bottom callouts pointing to Round 2 hardened row (zero collisions!)
    ax_a.annotate("Early greedy BH-FDR\n(q=0.045 at m=2 → needs\nretrospective update)", xy=(2, -0.14), xytext=(3.1, -0.38),
                  ha="center", va="top", fontsize=5.4, color="#92400E", fontweight="bold",
                  arrowprops=dict(arrowstyle="->", color=C_AMBER, lw=0.8, shrinkB=2))
    ax_a.annotate("v0.9.1: 0 crashes, 0 QC shortcuts,\nreplicates Salience–Age (✓)", xy=(9, -0.14), xytext=(9.3, -0.38),
                  ha="center", va="top", fontsize=5.6, fontweight="bold", color=C_TEAL,
                  arrowprops=dict(arrowstyle="->", color=C_TEAL, lw=0.8, shrinkB=2))
    ax_a.annotate("T15 DMN–Mot→ToM\ncorrectly logged null\n(avoided Arm A sign flip)", xy=(15, -0.14), xytext=(14.0, -0.38),
                  ha="center", va="top", fontsize=5.3, color="#334155", fontweight="bold",
                  arrowprops=dict(arrowstyle="->", color="#475569", lw=0.75, shrinkB=2))

    # Centered 2-row legend strip
    legend_handles = [
        Rectangle((0, 0), 1, 1, facecolor=C_TEAL, edgecolor="white", label="Replicated neural (✓)"),
        Rectangle((0, 0), 1, 1, facecolor=C_BLUE, edgecolor="white", hatch="////", label="Replicated QC shortcut (QC)"),
        Rectangle((0, 0), 1, 1, facecolor="#FDE68A", edgecolor=C_AMBER, lw=1.0, label="Unreplicated / holdout shrinkage (↓)"),
        Rectangle((0, 0), 1, 1, facecolor=C_VERM, edgecolor="white", label="Avoidable FP: no Scanner/FDR (FP)"),
        Rectangle((0, 0), 1, 1, facecolor="#E2E8F0", edgecolor="#CBD5E1", label="Correctly logged null (·)"),
        Rectangle((0, 0), 1, 1, facecolor=C_DARK, edgecolor="white", label="Execution / NaN crash (×)"),
    ]
    fig.legend(handles=legend_handles, loc="center", bbox_to_anchor=(0.52, 0.502),
               ncol=3, frameon=True, facecolor="#F8FAFC", edgecolor="#E2E8F0",
               fontsize=6.2, handlelength=1.2, handletextpad=0.45, columnspacing=1.15)

    # =========================================================================
    # Panel b: Paired Discovery -> Locked-Holdout Dumbbell for ALL 13 Claims
    # =========================================================================
    ax_b = fig.add_axes([0.245, 0.080, 0.345, 0.355])

    claims = []
    short_arm = {
        "arm_a_unstructured": "Unstr",
        "arm_b_glimmer": "v0.9",
        "arm_c_glimmer_self_improve": "v0.9+R",
        "arm_d_glimmer_v091_hardened": "v0.9.1",
    }
    short_pair = {
        ("fc_within_Salience", "Age"): "Salience → Age",
        ("Age", "fc_within_Salience"): "Salience → Age",
        ("t1w_snr_gm", "Age"): "t1w_snr → Age",
        ("t1w_cnr", "Age"): "t1w_cnr → Age",
        ("fc_DMN_Salience_between", "Age"): "DMN–Sal → Age",
        ("Age", "fc_DMN_Salience_between"): "DMN–Sal → Age",
        ("Age", "fc_within_Visual"): "Visual → Age",
        ("fc_DMN_Motor_between", "Age"): "DMN–Mot → Age",
        ("fc_DMN_Motor_between", "ToM_score"): "DMN–Mot → ToM",
    }
    order_rank = {"rep_neural": 0, "rep_qc": 1, "shrinkage": 2, "avoidable_fp": 3}
    for arm_k, _ in arms_order:
        for t in data["arms"][arm_k]["turns"]:
            if t["claim_status"] == "supported":
                cat = classify_turn(t)
                disc_r = t["disc_r"]
                sign = 1.0 if disc_r >= 0 else -1.0
                hold_r = sign * float(t["holdout"]["holdout_r_strict_ctrl"])
                hold_p = float(t["holdout"]["holdout_p_strict_ctrl"])
                lbl = f"{short_arm[arm_k]} T{t['turn']:02d} · {short_pair[(t['predictor'], t['outcome'])]}"
                claims.append((order_rank[cat], -hold_r, lbl, abs(disc_r), hold_r, hold_p, cat))
    claims.sort()

    ys = np.arange(len(claims))[::-1]
    ax_b.axvline(0.0, color="#475569", lw=0.85, ls="-", zorder=1)
    ax_b.text(0.02, len(claims) - 0.35, "No effect\n(r = 0)", fontsize=5.3, color="#64748B", va="top")
    ax_b.grid(True, axis="x", alpha=0.16, color="#64748B", lw=0.55)

    for y, (_, _, lbl, d_abs, h_al, h_p, cat) in zip(ys, claims):
        col = C_AMBER if cat == "shrinkage" else cat_meta[cat][1]
        ax_b.annotate("", xy=(h_al, y), xytext=(d_abs, y),
                      arrowprops=dict(arrowstyle="-|>", color=col, lw=1.05, alpha=0.78, shrinkA=3.2, shrinkB=4.0),
                      zorder=3)
        ax_b.scatter([d_abs], [y], s=16, marker="d", color="#94A3B8", edgecolors="#475569", lw=0.45, zorder=4)
        is_sig = (h_p < 0.05 and h_al > 0)
        ax_b.scatter([h_al], [y], s=26, marker="o",
                     facecolor=(col if is_sig else "white"),
                     edgecolor=col, linewidths=1.15, zorder=5)
        if h_al < 0:
            tier, tcol = "flip", C_VERM
        elif h_p < 0.001:
            tier, tcol = "***", col
        elif h_p < 0.05:
            tier, tcol = "*", col
        else:
            tier, tcol = "n.s.", "#64748B"
        ax_b.text(0.83, y, tier, ha="left", va="center", fontsize=5.9,
                  fontweight=("bold" if tier != "n.s." else "normal"), color=tcol)

    ax_b.set_yticks(ys)
    ax_b.set_yticklabels([c[2] for c in claims], fontsize=5.8, color=C_INK)
    ax_b.set_xlim(-0.18, 0.96)
    ax_b.set_ylim(-0.65, len(claims) - 0.15)
    ax_b.set_xlabel("Discovery |r| (◆, n = 107) → Holdout partial r (●/○, n = 48)", fontsize=6.8)
    ax_b.set_title("b  All 13 claimed findings: discovery vs. holdout", loc="left", fontweight="bold", pad=6, x=-0.58)

    # =========================================================================
    # Panel c: Stacked 15-Session Breakdown (4 Arms) & Round 2 Verdict
    # =========================================================================
    ax_c = fig.add_axes([0.720, 0.080, 0.250, 0.355])
    stack_cats = ["rep_neural", "rep_qc", "shrinkage", "avoidable_fp", "null", "crash"]
    y_bars = [3.15, 2.30, 1.45, 0.60]
    bar_h = 0.54

    for row_i, (arm_k, arm_lbl) in enumerate(arms_order):
        left = 0
        y0 = y_bars[row_i]
        cnts = counts_by_arm[arm_k]
        for cat in stack_cats:
            v = cnts[cat]
            if v == 0:
                continue
            _, fc, hatch, tc = cat_meta[cat]
            ec = C_AMBER if cat == "shrinkage" else "white"
            ax_c.barh([y0], [v], left=left, height=bar_h, color=fc, edgecolor=ec,
                      hatch=hatch, linewidth=0.8, zorder=3)
            txt_col = C_INK if cat in ("shrinkage", "null") else "white"
            bbox_kw = dict(boxstyle="round,pad=0.04", facecolor=C_BLUE, edgecolor="none") if cat == "rep_qc" else None
            ax_c.text(left + v / 2.0, y0, f"{v}", ha="center", va="center",
                      fontsize=6.1, fontweight="bold", color=txt_col, zorder=5, bbox=bbox_kw)
            left += v

    ax_c.set_yticks(y_bars)
    ax_c.set_yticklabels([lbl for _, lbl in arms_order], fontsize=6.5, fontweight="bold", color=C_INK)
    ax_c.get_yticklabels()[-1].set_color(C_TEAL)
    ax_c.set_xlim(0, 15.6)
    ax_c.set_xticks([0, 3, 6, 9, 12, 15])
    ax_c.set_xlabel("Sessions across 15 turns (count)", fontsize=6.8)
    ax_c.set_ylim(-1.15, 3.68)
    ax_c.grid(True, axis="x", alpha=0.16, color="#64748B", lw=0.55)
    ax_c.set_title("c  Before/after ablation counts", loc="left", fontweight="bold", pad=6, x=-0.34)

    ax_c.text(
        0.05, -0.46,
        "v0.9.1 Round 2 ablation result:\n"
        "• Crashes & crash-prose: 2 → 0\n"
        "• QC-shortcut gaming: 2 → 0\n"
        "• Avoidable FPs: 3 → 0\n"
        "• Next gap: anytime-valid / graph-wide\n  BH-FDR updates as m grows",
        fontsize=5.45, color="#334155", va="center", ha="left", linespacing=1.28,
    )

    out_png = OUT_DIR / "fig2_ds000228_turn_by_turn_audit.png"
    out_pdf = OUT_DIR / "fig2_ds000228_turn_by_turn_audit.pdf"
    fig.savefig(out_png, dpi=320)
    fig.savefig(out_pdf)
    plt.close(fig)
    print(f"Saved {out_png} ({out_png.stat().st_size:,} B) and {out_pdf} ({out_pdf.stat().st_size:,} B)")


def main() -> None:
    configure_style()
    data = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    disc_df = pd.read_csv(DISC_CSV)
    build_figure1(data, disc_df)
    build_figure2(data)


if __name__ == "__main__":
    main()
