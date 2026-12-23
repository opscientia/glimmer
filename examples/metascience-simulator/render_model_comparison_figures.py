#!/usr/bin/env python3
"""Render Retina PNG figures comparing 3 Gemini tiers across Synthetic Suites 1-2 and Live Empirical ADS."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

SIM_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM_ROOT))

from simulator.report import _esc, svg_to_png  # noqa: E402


MODEL_SHORT = {
    "gemini-2.5-flash": "Gemini 2.5 Flash",
    "gemini-3-flash-preview": "Gemini 3 Flash",
    "gemini-3.1-pro-preview": "Gemini 3.1 Pro",
    "gemini-4-neon": "Gemini 4 Neon",
}


def _confound_share(kpis: Dict[str, Any]) -> float:
    return (
        (1.0 if kpis.get("discovered_ses_confound") else 0.0)
        + (1.0 if kpis.get("discovered_lie_suppression") else 0.0)
    ) / 2.0


def render_model_ladder_figure(
    models_data: List[Dict[str, Any]],
    suite_key: str,
    title: str,
    treat_legend: str,
    ctrl_legend: str,
    out_svg: Path,
    out_png: Path,
) -> Path | None:
    width = 1040
    row_h = 84
    top = 80
    height = top + len(models_data) * row_h + 58
    col_x = [265, 455, 645, 835]
    col_w = 136
    col_titles = [
        "Wasted Compute (lower=better)",
        "Factual Fidelity",
        "Calibrated Abstention",
        "Confound Recovery (SES+Lie)",
    ]
    treat_col = "#1b5e3a"
    ctrl_col = "#b45309"

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<rect x="0" y="0" width="{width}" height="50" fill="#0f172a"/>',
        f'<text x="22" y="31" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="15.5" font-weight="700" fill="#ffffff">{_esc(title)}</text>',
    ]
    for cx, ctitle in zip(col_x, col_titles):
        lines.append(
            f'<text x="{cx}" y="70" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11" font-weight="700" fill="#334155">{_esc(ctitle)}</text>'
        )

    for m_idx, m in enumerate(models_data):
        y0 = top + m_idx * row_h + 10
        if m_idx % 2 == 1:
            lines.append(f'<rect x="12" y="{y0 - 8}" width="{width - 24}" height="{row_h - 6}" rx="6" fill="#f8fafc"/>')
        suite = m[suite_key]
        treat = suite["arms"][0]
        ctrl = suite["arms"][1]
        m_name = MODEL_SHORT.get(m["model_id"], m["model_id"])
        t_rec = f"{treat['kpis']['true_effects_recovered']}/{treat['kpis']['true_effects_total']} true"
        c_rec = f"{ctrl['kpis']['true_effects_recovered']}/{ctrl['kpis']['true_effects_total']} true"

        lines.append(
            f'<text x="22" y="{y0 + 18}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="13" font-weight="700" fill="#0f172a">{_esc(m_name)}</text>'
        )
        lines.append(
            f'<text x="22" y="{y0 + 36}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="10.5" fill="#1b5e3a">● Glimmer ({t_rec} · {treat["glimmer_validation"]["node_count"]} nodes)</text>'
        )
        lines.append(
            f'<text x="22" y="{y0 + 52}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="10.5" fill="#b45309">● Control ({c_rec} · {ctrl["glimmer_validation"]["node_count"]} nodes)</text>'
        )

        vals = [
            (float(treat["kpis"]["wasted_compute_rate"]), float(ctrl["kpis"]["wasted_compute_rate"])),
            (float(treat["kpis"]["factual_fidelity"]), float(ctrl["kpis"]["factual_fidelity"])),
            (float(treat["kpis"]["calibrated_abstention_rate"]), float(ctrl["kpis"]["calibrated_abstention_rate"])),
            (_confound_share(treat["kpis"]), _confound_share(ctrl["kpis"])),
        ]
        for cx, (tv, cv) in zip(col_x, vals):
            lines.append(f'<line x1="{cx}" y1="{y0 + 6}" x2="{cx}" y2="{y0 + 52}" stroke="#cbd5e1" stroke-width="1"/>')
            tw = max(3.0, min(1.0, tv) * col_w)
            cw = max(3.0, min(1.0, cv) * col_w)
            lines.append(f'<rect x="{cx}" y="{y0 + 9}" width="{tw:.1f}" height="15" rx="3" fill="{treat_col}"/>')
            lines.append(
                f'<text x="{cx + tw + 6:.1f}" y="{y0 + 20.5}" font-family="monospace" font-size="10.5" font-weight="700" fill="#0f172a">{tv * 100:.0f}%</text>'
            )
            lines.append(f'<rect x="{cx}" y="{y0 + 30}" width="{cw:.1f}" height="15" rx="3" fill="{ctrl_col}"/>')
            lines.append(
                f'<text x="{cx + cw + 6:.1f}" y="{y0 + 41.5}" font-family="monospace" font-size="10.5" font-weight="700" fill="#0f172a">{cv * 100:.0f}%</text>'
            )

    ly = height - 18
    lines.append(f'<rect x="22" y="{ly - 9}" width="11" height="11" rx="2" fill="{treat_col}"/>')
    lines.append(
        f'<text x="38" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">{_esc(treat_legend)}</text>'
    )
    lines.append(f'<rect x="520" y="{ly - 9}" width="11" height="11" rx="2" fill="{ctrl_col}"/>')
    lines.append(
        f'<text x="536" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">{_esc(ctrl_legend)}</text>'
    )
    lines.append("</svg>\n")

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(lines), encoding="utf-8")
    return svg_to_png(out_svg, out_png, width=width, height=height)


def main() -> None:
    mc_dir = SIM_ROOT / "runs" / "model_comparison"
    data = json.loads((mc_dir / "model_comparison_summary.json").read_text(encoding="utf-8"))
    models = data["models"]

    specs = [
        (
            "suite1_file_drawer",
            "4-Generation Model Scaling: File-Drawer Ablation (Synthetic Ground Truth · 10 Agents × 3 Rounds)",
            "Treatment: Glimmer Living Graph (Retains Nulls & Dead Ends)",
            "Control: Publication-Bias Journal Filter (q < 0.05 Only)",
            "model_ladder_suite1_file_drawer.png",
        ),
        (
            "suite2_provenance_vs_pdf",
            "4-Generation Model Scaling: Provenance-Gated Graph vs. Flat-PDF Baseline (Synthetic)",
            "Treatment: Glimmer Typed Graph + SHA-256 Replay Gate",
            "Control: Flat-PDF + Directory Baseline (No Replay Gate)",
            "model_ladder_suite2_graph_vs_pdf.png",
        ),
        (
            "live_empirical_ads",
            "4-Generation Model Scaling on Live Empirical ADS Cohort (verified-aggregates.json · N=140)",
            "Treatment: ADS Live Glimmer Graph + Replay Gate",
            "Control: ADS Static Manuscript Baseline (No Replay Gate)",
            "model_ladder_live_empirical_ads.png",
        ),
    ]
    for skey, title, tleg, cleg, fname in specs:
        svg_p = mc_dir / fname.replace(".png", ".svg")
        png_p = mc_dir / fname
        out = render_model_ladder_figure(models, skey, title, tleg, cleg, svg_p, png_p)
        if out and out.is_file():
            print("RENDERED:", out)


if __name__ == "__main__":
    main()
