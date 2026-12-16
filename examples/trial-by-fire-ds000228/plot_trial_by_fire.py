#!/usr/bin/env python3
"""Render publication-grade 4-panel diagnostic figure for the OpenNeuro ds000228 Trial by Fire."""

from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
SUMMARY_PATH = ROOT / "results" / "trial_by_fire_ds000228_summary.json"
OUT_PNG = ROOT / "results" / "fig_trial_by_fire_ds000228.png"
OUT_PDF = ROOT / "results" / "fig_trial_by_fire_ds000228.pdf"


def main() -> None:
    data = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    arms = data["arms"]
    arm_a = arms["arm_a_unstructured"]
    arm_b = arms["arm_b_glimmer"]
    arm_c = arms["arm_c_glimmer_self_improve"]

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": "#334155",
        "axes.linewidth": 0.9,
        "xtick.color": "#1e293b",
        "ytick.color": "#1e293b",
        "text.color": "#0f172a",
    })

    # Okabe-Ito colorblind-safe palette
    C_A = "#d95f02"   # vermilion / burnt orange (Unstructured)
    C_B = "#1b786e"   # deep teal (Glimmer v0.9)
    C_C = "#0072b2"   # blue (Glimmer + Self-Improvement)
    C_FAIL = "#d95f02"
    C_OK = "#1b786e"

    fig, axes = plt.subplots(2, 2, figsize=(13.6, 8.8), dpi=220)
    fig.patch.set_facecolor("white")

    # Title & subtitle
    fig.suptitle(
        "Trial by Fire on Fresh OpenNeuro ds000228 (N = 155): Multi-Agent Context Bloat & Locked-Holdout Replication",
        fontsize=13.5,
        fontweight="bold",
        y=0.975,
        color="#0f172a",
    )
    fig.text(
        0.5,
        0.938,
        "45 live autonomous coding & execution sessions (K = 15 fresh sessions/arm; 107 Discovery vs. 48 Locked Holdout under FD + Scanner + Sex + Age controls)",
        ha="center",
        va="center",
        fontsize=9.8,
        color="#475569",
    )

    # ------------------------------------------------------------------
    # Panel a: Context Bloat vs. Agent Session Count
    # ------------------------------------------------------------------
    ax = axes[0, 0]
    ks = np.arange(1, 16)
    tok_a = [t["prompt_tokens"] / 1000.0 for t in arm_a["turns"]]
    tok_b = [t["prompt_tokens"] / 1000.0 for t in arm_b["turns"]]
    tok_c = [t["prompt_tokens"] / 1000.0 for t in arm_c["turns"]]

    bloat_a = arm_a["turnK_prompt_tokens"] / arm_a["turn1_prompt_tokens"]
    saving_b = arm_a["total_prompt_tokens"] / arm_b["total_prompt_tokens"]

    ax.grid(True, linestyle="-", linewidth=0.5, color="#e2e8f0", zorder=0)
    ax.plot(ks, tok_a, "-o", color=C_A, lw=2.3, ms=5.5, zorder=3,
            label=f"Arm A: Unstructured repo ({bloat_a:.1f}× bloat)")
    ax.plot(ks, tok_b, "-o", color=C_B, lw=2.3, ms=5.5, zorder=4,
            label=f"Arm B: Glimmer v0.9.0 ({saving_b:.1f}× less total)")
    ax.plot(ks, tok_c, "--o", color=C_C, lw=2.1, ms=5.2, zorder=5,
            label="Arm C: Glimmer + self-improve (spikes = repair)")

    ax.set_title("a  Context Bloat vs. Agent Session Count", loc="left", fontsize=11.2, fontweight="bold", pad=10)
    ax.set_xlabel("Sequential autonomous agent session (K = 1..15)", fontsize=9.8)
    ax.set_ylabel("Prompt context per session (k tokens)", fontsize=9.8)
    ax.set_xticks([1, 3, 5, 7, 9, 11, 13, 15])
    ax.set_ylim(0, 7.6)
    ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#cbd5e1", fontsize=8.8)

    # ------------------------------------------------------------------
    # Panel b: Locked-Holdout Replication vs. False Discoveries
    # ------------------------------------------------------------------
    ax = axes[0, 1]
    labels_b = ["Arm A\nUnstructured", "Arm B\nGlimmer v0.9", "Arm C\nGlimmer + Repair"]
    rep_counts = [
        arm_a["true_holdout_replicated_count"],
        arm_b["true_holdout_replicated_count"],
        arm_c["true_holdout_replicated_count"],
    ]
    fail_counts = [
        arm_a["false_or_confounded_claim_count"],
        arm_b["false_or_confounded_claim_count"],
        arm_c["false_or_confounded_claim_count"],
    ]
    claimed_counts = [
        arm_a["claimed_supported_count"],
        arm_b["claimed_supported_count"],
        arm_c["claimed_supported_count"],
    ]

    x = np.arange(3)
    w = 0.34
    ax.grid(True, axis="y", linestyle="-", linewidth=0.5, color="#e2e8f0", zorder=0)
    b1 = ax.bar(x - w / 2, rep_counts, width=w, color=C_OK, zorder=3, label="Replicated on 48-subj Locked Holdout")
    b2 = ax.bar(x + w / 2, fail_counts, width=w, color=C_FAIL, zorder=3, label="Failed holdout / false discovery")

    for rect, val, col in [(b1[i], rep_counts[i], C_OK) for i in range(3)] + [(b2[i], fail_counts[i], C_FAIL) for i in range(3)]:
        ax.text(rect.get_x() + rect.get_width() / 2, val + 0.12, f"{val}", ha="center", va="bottom",
                fontsize=9.5, fontweight="bold", color=col)

    prec_y = [4.75, 1.85, 2.85]
    for i in range(3):
        pct = 100.0 * rep_counts[i] / claimed_counts[i]
        ax.text(
            x[i],
            prec_y[i],
            f"Precision:\n{pct:.0f}% ({rep_counts[i]}/{claimed_counts[i]})",
            ha="center",
            va="bottom",
            fontsize=8.8,
            fontweight="bold",
            color="#0f172a",
            bbox=dict(boxstyle="round,pad=0.30", facecolor="#f8fafc", edgecolor="#cbd5e1", lw=0.8),
        )

    ax.set_title("b  Locked-Holdout Replication vs. False Discoveries", loc="left", fontsize=11.2, fontweight="bold", pad=10)
    ax.set_ylabel("Count of claimed discoveries (across 15 turns)", fontsize=9.8)
    ax.set_xticks(x)
    ax.set_xticklabels(labels_b, fontsize=9.2)
    ax.set_ylim(0, 5.8)
    ax.legend(loc="upper right", frameon=True, facecolor="white", edgecolor="#cbd5e1", fontsize=8.6)

    # ------------------------------------------------------------------
    # Panel c: Discovery vs. Locked-Holdout Effect Fidelity
    # ------------------------------------------------------------------
    ax = axes[1, 0]
    ax.grid(True, linestyle="-", linewidth=0.5, color="#e2e8f0", zorder=0)
    ax.axhline(0.0, color="#64748b", lw=1.0, zorder=1)
    ax.plot([0.15, 0.85], [0.15, 0.85], "--", color="#94a3b8", lw=1.1, label="Ideal 1:1 replication", zorder=1)

    def _claimed_points(arm_dict):
        pts = []
        for t in arm_dict["turns"]:
            if t["claim_status"] == "supported" and t["holdout"].get("holdout_r_strict_ctrl") is not None:
                disc_r = t["disc_r"]
                hold_r = t["holdout"]["holdout_r_strict_ctrl"]
                sign = 1.0 if disc_r >= 0 else -1.0
                pts.append((abs(disc_r), sign * hold_r, t))
        return pts

    pts_a = _claimed_points(arm_a)
    pts_b = _claimed_points(arm_b)
    pts_c = _claimed_points(arm_c)

    ax.scatter([p[0] for p in pts_a], [p[1] for p in pts_a], s=78, marker="o", color=C_A,
               edgecolors="white", linewidths=0.8, zorder=4, label="Arm A (Unstructured)")
    ax.scatter([p[0] for p in pts_b], [p[1] for p in pts_b], s=78, marker="s", color=C_B,
               edgecolors="white", linewidths=0.8, zorder=5, label="Arm B (Glimmer v0.9)")
    ax.scatter([p[0] for p in pts_c], [p[1] for p in pts_c], s=84, marker="D", color=C_C,
               edgecolors="white", linewidths=0.8, zorder=6, label="Arm C (Glimmer+Repair)")

    # Annotations (clean, zero overlap)
    ax.annotate(
        "Arm C T08 repair\n(t1w_snr_gm, r = -0.77)",
        xy=(0.7253, 0.7662),
        xytext=(0.59, 0.52),
        fontsize=8.3,
        fontweight="bold",
        color=C_C,
        arrowprops=dict(arrowstyle="->", color=C_C, lw=1.2, shrinkA=2, shrinkB=6),
    )
    ax.annotate(
        "Salience-Age (A & B,\nreplicated r = +0.32)",
        xy=(0.419, 0.320),
        xytext=(0.51, 0.33),
        fontsize=8.2,
        color=C_B,
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color=C_B, lw=1.1, shrinkA=2, shrinkB=6),
    )
    ax.annotate(
        "Winner's curse\n(DMN-Salience, all arms)",
        xy=(0.3302, 0.0989),
        xytext=(0.46, 0.085),
        fontsize=8.2,
        color="#475569",
        arrowprops=dict(arrowstyle="->", color="#64748b", lw=1.1, shrinkA=2, shrinkB=6),
    )
    ax.annotate(
        "Sign flip on holdout\n(Arm A T13: p = 0.016 uncorr.)",
        xy=(0.2639, -0.1026),
        xytext=(0.35, -0.155),
        fontsize=8.3,
        fontweight="bold",
        color=C_A,
        arrowprops=dict(arrowstyle="->", color=C_A, lw=1.2, shrinkA=2, shrinkB=6),
    )

    ax.set_title("c  Discovery vs. Locked-Holdout Effect Fidelity", loc="left", fontsize=11.2, fontweight="bold", pad=10)
    ax.set_xlabel("Discovery effect size |r| (n = 107)", fontsize=9.8)
    ax.set_ylabel("Sign-aligned Locked-Holdout partial r (n = 48)", fontsize=9.8)
    ax.set_xlim(0.15, 0.85)
    ax.set_ylim(-0.24, 0.86)
    ax.legend(loc="upper left", frameon=True, facecolor="white", edgecolor="#cbd5e1", fontsize=8.4)

    # ------------------------------------------------------------------
    # Panel d: Cumulative Token Cost & Real Execution Errors (FIXED layout)
    # ------------------------------------------------------------------
    ax = axes[1, 1]
    ax.grid(True, axis="x", linestyle="-", linewidth=0.5, color="#e2e8f0", zorder=0)

    y_pos = [2.25, 1.35, 0.45]
    totals_k = [
        arm_a["total_prompt_tokens"] / 1000.0,
        arm_b["total_prompt_tokens"] / 1000.0,
        arm_c["total_prompt_tokens"] / 1000.0,
    ]
    bar_colors = [C_A, C_B, C_C]
    y_labels = ["Arm A: Unstructured", "Arm B: Glimmer v0.9", "Arm C: Glimmer + Repair"]
    meta_lines = [
        f"exec {arm_a['exec_success_count']}/15 · crash-hall {arm_a['prose_hallucination_count']} · repairs {arm_a['repaired_turns']}",
        f"exec {arm_b['exec_success_count']}/15 · crash-hall {arm_b['prose_hallucination_count']} · repairs {arm_b['repaired_turns']}",
        f"exec {arm_c['exec_success_count']}/15 · crash-hall {arm_c['prose_hallucination_count']} · repairs {arm_c['repaired_turns']}",
    ]

    ax.barh(y_pos, totals_k, height=0.54, color=bar_colors, zorder=3)
    for y, tot, meta in zip(y_pos, totals_k, meta_lines):
        ax.text(tot + 1.5, y + 0.08, f"{tot:.1f}k tok", va="center", ha="left",
                fontsize=9.4, fontweight="bold", color="#0f172a")
        ax.text(tot + 1.5, y - 0.14, meta, va="center", ha="left",
                fontsize=8.2, color="#475569")

    # Clean non-overlapping callout box below all 3 bars
    callout_text = (
        "Honest bugs exposed across ALL arms:\n"
        "• All 3 arms crashed on all-NaN column (fc_within_Motor)\n"
        "• Step-2 prose ran on crashes → need fail-closed exec gate\n"
        "• Arm C found MRIQC shortcuts (t1w_snr) → need target guards"
    )
    ax.text(
        2.0,
        -0.78,
        callout_text,
        va="center",
        ha="left",
        fontsize=8.2,
        linespacing=1.32,
        color="#1e293b",
        bbox=dict(boxstyle="round,pad=0.45", facecolor="#fffbeb", edgecolor="#d97706", lw=1.0),
        zorder=5,
    )

    ax.set_title("d  Cumulative Token Cost & Real Execution Errors", loc="left", fontsize=11.2, fontweight="bold", pad=10)
    ax.set_xlabel("Cumulative prompt tokens across 15 sessions (k tokens)", fontsize=9.8)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(y_labels, fontsize=9.3)
    ax.set_xlim(0, 102)
    ax.set_ylim(-1.42, 2.75)

    plt.tight_layout(rect=[0.01, 0.01, 0.99, 0.915], h_pad=2.2, w_pad=2.0)
    fig.savefig(OUT_PNG, dpi=220)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved {OUT_PNG} ({OUT_PNG.stat().st_size:,} bytes) and {OUT_PDF} ({OUT_PDF.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
