#!/usr/bin/env python3
"""
Figure 1: High-Affordance System Architecture Overview of Glimmer (v0.9.1)
("How Glimmer Works: From Static PDFs to a Living, Self-Correcting Research Graph")

Designed as a clean Nature / NeurIPS visual hero diagram (9.6 x 4.8 in, 320 DPI,
editable Type-42 PDF, Okabe-Ito palette, crisp whitespace, plain-English labels —
zero cryptic jargon like "1-stage vs 2-stage").
"""
from __future__ import annotations

from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

OUT_DIR = Path(__file__).resolve().parent / "figures"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_PNG = OUT_DIR / "fig1_glimmer_architecture_overview.png"
OUT_PDF = OUT_DIR / "fig1_glimmer_architecture_overview.pdf"

# Palette (Okabe-Ito harmonized + clean editorial neutrals)
C_INK     = "#0F172A"
C_SUB     = "#475569"
C_TEAL    = "#0F766E"
C_TEAL_BG = "#ECFDF5"
C_BLUE    = "#0369A1"
C_BLUE_BG = "#F0F9FF"
C_VERM    = "#C2410C"
C_VERM_BG = "#FFF7ED"
C_AMB     = "#B45309"
C_AMB_BG  = "#FFFBEB"
C_SLATE   = "#CBD5E1"
C_ZONE_BG = "#F8FAFC"
C_BORDER  = "#94A3B8"


def box(ax, x, y, w, h, title, subtitle="", *, fc="#FFFFFF", ec="#334155", lw=1.0,
        title_color=C_INK, sub_color=C_SUB, title_size=7.4, sub_size=6.1, rad=0.013, bold=True):
    p = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.005,rounding_size={rad}",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=3,
    )
    ax.add_patch(p)
    if subtitle:
        n_lines = subtitle.count("\n") + 1
        ty = y + h * (0.76 if n_lines >= 2 else 0.67)
        sy = y + h * (0.34 if n_lines >= 2 else 0.28)
        ax.text(x + w / 2, ty, title, ha="center", va="center",
                fontsize=title_size, fontweight="bold" if bold else "normal", color=title_color, zorder=4)
        ax.text(x + w / 2, sy, subtitle, ha="center", va="center", linespacing=1.22,
                fontsize=sub_size, color=sub_color, zorder=4)
    else:
        ax.text(x + w / 2, y + h / 2, title, ha="center", va="center",
                fontsize=title_size, fontweight="bold" if bold else "normal", color=title_color, zorder=4)


def arrow(ax, x1, y1, x2, y2, *, color="#475569", lw=1.1, rad=0.0, ls="-", label="", lx=None, ly=None, lcol=None):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle="-|>,head_length=4.5,head_width=2.6",
        connectionstyle=f"arc3,rad={rad}",
        color=color, linewidth=lw, linestyle=ls, zorder=5,
    )
    ax.add_patch(arr)
    if label:
        mx = (x1 + x2) / 2 if lx is None else lx
        my = (y1 + y2) / 2 if ly is None else ly
        ax.text(mx, my, label, ha="center", va="center", fontsize=5.8,
                fontweight="bold", color=lcol or color,
                bbox=dict(boxstyle="round,pad=0.14", fc="#FFFFFF", ec="none", alpha=0.88), zorder=6)


def zone(ax, x, y, w, h, num, heading, subheading):
    p = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.008,rounding_size=0.018",
        facecolor=C_ZONE_BG, edgecolor="#CBD5E1", linewidth=0.95, zorder=1,
    )
    ax.add_patch(p)
    # Numbered header badge
    badge = FancyBboxPatch(
        (x + 0.012, y + h - 0.068), 0.028, 0.044,
        boxstyle="round,pad=0.003,rounding_size=0.009",
        facecolor=C_INK, edgecolor="none", zorder=2,
    )
    ax.add_patch(badge)
    ax.text(x + 0.026, y + h - 0.046, num, ha="center", va="center",
            fontsize=7.3, fontweight="bold", color="#FFFFFF", zorder=3)
    ax.text(x + 0.050, y + h - 0.036, heading, ha="left", va="center",
            fontsize=8.2, fontweight="bold", color=C_INK, zorder=3)
    ax.text(x + 0.050, y + h - 0.067, subheading, ha="left", va="center",
            fontsize=6.2, color=C_SUB, zorder=3)


def main() -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
    })

    fig, ax = plt.subplots(figsize=(10.6, 5.35), dpi=320)
    fig.subplots_adjust(left=0.008, right=0.992, top=0.985, bottom=0.015)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    fig.patch.set_facecolor("#FFFFFF")

    # Main Title & Subtitle
    ax.text(0.018, 0.962, "How Glimmer works: a living, verifiable Research-Object Knowledge Graph for multi-agent science",
            fontsize=10.5, fontweight="bold", color=C_INK, ha="left", va="center")
    ax.text(0.018, 0.922, "Replaces static PDFs and uncalibrated single-pass AI audits with hash-pinned provenance, a 3-state Verify-Before-Refute gate, and automatic impact alerts",
            fontsize=7.3, color=C_SUB, ha="left", va="center")

    # =========================================================================
    # ZONE 1 (Left): Typed Hash-Pinned Research Graph
    # =========================================================================
    zone(ax, 0.018, 0.085, 0.295, 0.795, "1", "Typed Research Graph", "Plain-text YAML + Markdown · Git-native")

    box(ax, 0.035, 0.675, 0.125, 0.095, "Raw Dataset", "SHA-256 pinned\nBIDS / CSV / DOI", fc=C_BLUE_BG, ec=C_BLUE, title_color=C_BLUE)
    box(ax, 0.175, 0.675, 0.122, 0.095, "Experiment", "Pre-registered\n(glimmer prereg)", fc=C_BLUE_BG, ec=C_BLUE, title_color=C_BLUE)

    box(ax, 0.035, 0.515, 0.262, 0.105, "Executed Run-Record & Code",
        "Exit-0 receipt · Upstream RNG/AST Guard\n(blocks synthetic np.random placeholder leaks)",
        fc="#FFFFFF", ec=C_TEAL, lw=1.2, title_color=C_TEAL)

    box(ax, 0.035, 0.360, 0.262, 0.102, "Claim / Finding Node",
        "Mutable 3-state status: Provisional | Supported | Refuted\nLinked to exact dataset, code & review receipts",
        fc=C_AMB_BG, ec=C_AMB, lw=1.1, title_color=C_AMB)

    box(ax, 0.035, 0.220, 0.124, 0.092, "Literature", "Crossref / arXiv\nPMC full text", fc="#FFFFFF", ec=C_BORDER)
    box(ax, 0.173, 0.220, 0.124, 0.092, "Manuscript", "RFC-009 linted\nagainst graph", fc="#FFFFFF", ec=C_BORDER)

    # Public + Private Federation footer inside Zone 1
    box(ax, 0.035, 0.105, 0.262, 0.082, "Public Canonical Graph  +  Private Overlay",
        "Shared public hub + local firewall for embargoed cohorts",
        fc="#F1F5F9", ec="#64748B", lw=0.85, title_size=6.5, sub_size=5.7)

    # Arrows inside Zone 1
    arrow(ax, 0.097, 0.675, 0.115, 0.620, color=C_BLUE)
    arrow(ax, 0.236, 0.675, 0.215, 0.620, color=C_BLUE)
    arrow(ax, 0.166, 0.515, 0.166, 0.462, color=C_TEAL)
    arrow(ax, 0.097, 0.312, 0.120, 0.360, color="#64748B", ls="--")
    arrow(ax, 0.215, 0.360, 0.235, 0.312, color="#64748B")

    # =========================================================================
    # ZONE 2 (Center): 3-State Verify-Before-Refute Gate + 9-Invariant Doctor
    # =========================================================================
    zone(ax, 0.338, 0.085, 0.328, 0.795, "2", "Verify-Before-Refute Gate", "Asymmetric burden of proof · 9-invariant Doctor")

    # Top input banner
    box(ax, 0.356, 0.690, 0.292, 0.082, "Stage 1: Fast Screen / Replication",
        "Cheap check on data, schema, or literature anchor", fc="#FFFFFF", ec="#475569", lw=1.0)

    # Decision diamond-like pill
    box(ax, 0.376, 0.555, 0.252, 0.082, "Stage-2 Asymmetric Gate",
        "Triggered ONLY on proposed refutations\n(presumes claim valid until exit-0 proof)",
        fc=C_BLUE_BG, ec=C_BLUE, lw=1.25, title_color=C_BLUE)

    # Three crisp epistemic output states!
    box(ax, 0.354, 0.365, 0.090, 0.118, "SUPPORTED", "Clean pass OR\nfalse alarm\ncleared (74%)",
        fc=C_TEAL_BG, ec=C_TEAL, lw=1.2, title_color=C_TEAL, title_size=6.8, sub_size=5.6)

    box(ax, 0.457, 0.365, 0.092, 0.118, "ABSTAINED", "Code crashed\n(exit != 0)\nstays Provisional",
        fc=C_AMB_BG, ec=C_AMB, lw=1.2, title_color=C_AMB, title_size=6.8, sub_size=5.6)

    box(ax, 0.562, 0.365, 0.090, 0.118, "REFUTED", "Exit-0 / SymPy\nconcrete defect\nproven",
        fc=C_VERM_BG, ec=C_VERM, lw=1.2, title_color=C_VERM, title_size=6.8, sub_size=5.6)

    # 9-Invariant Doctor bar below
    box(ax, 0.356, 0.215, 0.292, 0.098, "glimmer doctor (9 Deterministic Invariants)",
        "Blocks dangling refs · hash drift · crashed refutations\nunresolved gating reviews · RNG leaks · firewall violations",
        fc="#FFFFFF", ec=C_INK, lw=1.1, title_size=7.0, sub_size=5.7)

    # Contrast callout at bottom of Zone 2
    box(ax, 0.356, 0.105, 0.292, 0.082, "Why not a Single-Pass Skeptic?",
        "Uncalibrated single-pass AI flags 53–74% false alarms\nand destroys valid science (p = 0.0024 on N = 97 tasks)",
        fc="#FEF2F2", ec="#DC2626", lw=0.85, title_color="#991B1B", title_size=6.7, sub_size=5.6)

    # Arrows inside Zone 2
    arrow(ax, 0.502, 0.690, 0.502, 0.637, color="#475569", label="flag?", lx=0.532, ly=0.664)
    arrow(ax, 0.415, 0.555, 0.399, 0.483, color=C_TEAL, label="pass/clear", lx=0.382, ly=0.520)
    arrow(ax, 0.503, 0.555, 0.503, 0.483, color=C_AMB, label="crash", lx=0.503, ly=0.520)
    arrow(ax, 0.590, 0.555, 0.607, 0.483, color=C_VERM, label="proven", lx=0.625, ly=0.520)
    arrow(ax, 0.502, 0.365, 0.502, 0.313, color=C_INK)

    # Bridge arrow Zone 1 -> Zone 2
    arrow(ax, 0.297, 0.411, 0.356, 0.720, color=C_INK, lw=1.2, rad=-0.16)

    # =========================================================================
    # ZONE 3 (Right): Multi-Agent & Field-Scale Consequences
    # =========================================================================
    zone(ax, 0.690, 0.085, 0.292, 0.795, "3", "Self-Correcting Output", "Machine-actionable downstream impact")

    box(ax, 0.708, 0.640, 0.256, 0.132, "Blast-Radius Alerts (glimmer impact)",
        "Refuting a claim auto-flags every citing\ndraft & downstream finding in O(|V|+|E|)\n→ 0% Gen-4 error survival (vs 50% prose)",
        fc=C_VERM_BG, ec=C_VERM, lw=1.1, title_color=C_VERM, title_size=6.9, sub_size=5.8)

    box(ax, 0.708, 0.468, 0.256, 0.132, "O(1) Stall-Refresh Memory",
        "Next agent session reads 1 verified graph\nnode instead of N concatenated prose logs\n→ 2.0×–3.4× smaller context at scale",
        fc=C_TEAL_BG, ec=C_TEAL, lw=1.1, title_color=C_TEAL, title_size=6.9, sub_size=5.8)

    box(ax, 0.708, 0.296, 0.256, 0.132, "Claimable Open-Question Queue",
        "Confirmed literature gaps emit typed\nstatus: open .md concept nodes with exact\ncontrols (SymPy / PMC / dataset re-tests)",
        fc=C_BLUE_BG, ec=C_BLUE, lw=1.1, title_color=C_BLUE, title_size=6.9, sub_size=5.8)

    box(ax, 0.708, 0.105, 0.256, 0.150, "Human & Swarm Bandwidth",
        "• Humans audit verified graph diffs, not\n  raw agent prose transcripts\n• Parallel agents inherit clean state\n• Publicly timestamped before claims",
        fc="#FFFFFF", ec="#475569", lw=0.95, title_size=7.0, sub_size=5.8)

    # Bridge arrows Zone 2 -> Zone 3
    arrow(ax, 0.652, 0.435, 0.708, 0.700, color=C_VERM, lw=1.2, rad=-0.12)
    arrow(ax, 0.652, 0.415, 0.708, 0.534, color=C_TEAL, lw=1.2, rad=0.05)
    arrow(ax, 0.652, 0.395, 0.708, 0.362, color=C_BLUE, lw=1.2, rad=0.06)

    # Bottom plain-English legend strip
    ax.text(0.018, 0.036,
            "Plain-English naming key:   Static Preprint Archive = flat prose retrieval (AgentRxiv)   ·   "
            "Single-Pass Skeptic = uncalibrated 1-shot AI auditor   ·   "
            "Glimmer = Living Graph + Verify-Before-Refute Gate",
            fontsize=6.9, color=C_SUB, ha="left", va="center", style="italic")

    fig.savefig(OUT_PNG, dpi=320)
    fig.savefig(OUT_PDF)
    plt.close(fig)
    print(f"Saved:\n  {OUT_PNG}\n  {OUT_PDF}")


if __name__ == "__main__":
    main()
