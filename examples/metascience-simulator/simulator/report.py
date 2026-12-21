"""Markdown + JSON + publication-grade SVG & PNG comparison report generator."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


CHROME_BIN = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def _esc(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def svg_to_png(svg_path: Path, png_path: Path, width: int = 800, height: int = 380) -> Optional[Path]:
    """Render an SVG file into a crisp high-DPI PNG via headless Chrome if installed."""
    if not CHROME_BIN.is_file():
        return None
    html_path = svg_path.with_suffix(".render.html")
    svg_text = svg_path.read_text(encoding="utf-8")
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<style>html,body{margin:0;padding:0;background:#fff;overflow:hidden;}"
        "svg{display:block;width:100vw;height:auto;}</style></head>"
        f"<body>{svg_text}</body></html>"
    )
    html_path.write_text(html, encoding="utf-8")
    try:
        subprocess.run(
            [
                str(CHROME_BIN),
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-device-scale-factor=2",
                f"--window-size={width},{height}",
                f"--screenshot={png_path}",
                f"file://{html_path}",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    finally:
        if html_path.is_file():
            html_path.unlink()
    return png_path if png_path.is_file() else None


def _render_comparison_svg(suite_summary: Dict[str, Any]) -> Tuple[str, int, int]:
    """Emit a clean publication-style SVG comparing primary KPIs across arms."""
    arms = suite_summary["arms"]
    has_drift = any(a["kpis"].get("stale_quarantine_rate") is not None for a in arms)
    metrics_spec = [
        ("Factual Fidelity", "factual_fidelity"),
        ("Calibrated Abstention", "calibrated_abstention_rate"),
        ("Wasted Compute (lower=better)", "wasted_compute_rate"),
        ("True Effects Share", "_true_share"),
    ]
    if has_drift:
        metrics_spec.append(("Stale Claims Quarantined", "stale_quarantine_rate"))
    else:
        metrics_spec.append(("Confound Recovery (SES+Lie)", "_confound_share"))

    width = 760
    row_h = 54
    top = 64
    height = top + len(metrics_spec) * row_h + 54
    bar_x = 248
    bar_w = 420
    arm_colors = ["#1b5e3a", "#b45309", "#2f5597", "#6b7280"]

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<rect x="0" y="0" width="{width}" height="46" fill="#f8fafc"/>',
        f'<line x1="0" y1="46" x2="{width}" y2="46" stroke="#e2e8f0" stroke-width="1"/>',
        f'<text x="20" y="29" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="14.5" font-weight="700" fill="#0f172a">{_esc(suite_summary["suite_title"])}</text>',
    ]

    # Grid lines at 0%, 25%, 50%, 75%, 100%
    grid_bottom = top + len(metrics_spec) * row_h - 10
    for pct in (0.0, 0.25, 0.5, 0.75, 1.0):
        gx = bar_x + pct * bar_w
        lines.append(
            f'<line x1="{gx:.1f}" y1="{top - 6}" x2="{gx:.1f}" y2="{grid_bottom}" '
            f'stroke="{"#cbd5e1" if pct == 0 else "#f1f5f9"}" stroke-width="1"/>'
        )
        lines.append(
            f'<text x="{gx:.1f}" y="{grid_bottom + 14}" text-anchor="middle" '
            f'font-family="monospace" font-size="9.5" fill="#64748b">{int(pct * 100)}%</text>'
        )

    for m_idx, (label, key) in enumerate(metrics_spec):
        y0 = top + m_idx * row_h
        lines.append(
            f'<text x="{bar_x - 14}" y="{y0 + 21}" text-anchor="end" '
            f'font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="12" font-weight="500" fill="#1e293b">{_esc(label)}</text>'
        )
        for a_idx, arm in enumerate(arms):
            kpis = arm["kpis"]
            if key == "_true_share":
                val = kpis["true_effects_recovered"] / max(kpis["true_effects_total"], 1)
            elif key == "_confound_share":
                val = (
                    (1.0 if kpis.get("discovered_ses_confound") else 0.0)
                    + (1.0 if kpis.get("discovered_lie_suppression") else 0.0)
                ) / 2.0
            else:
                val = float(kpis.get(key) or 0.0)
            w = max(3.0, min(1.0, val) * bar_w)
            by = y0 + 2 + a_idx * 17
            col = arm_colors[a_idx % len(arm_colors)]
            lines.append(f'<rect x="{bar_x}" y="{by}" width="{w:.1f}" height="13" rx="3" fill="{col}"/>')
            lines.append(
                f'<text x="{bar_x + w + 7:.1f}" y="{by + 10.5}" font-family="monospace" font-size="10.5" font-weight="600" fill="#0f172a">{val * 100:.1f}%</text>'
            )

    # Legend at bottom
    lx = 20
    ly = height - 16
    for idx, arm in enumerate(arms):
        col = arm_colors[idx % len(arm_colors)]
        lines.append(f'<rect x="{lx}" y="{ly - 9}" width="11" height="11" rx="2" fill="{col}"/>')
        lines.append(
            f'<text x="{lx + 16}" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="500" fill="#334155">{_esc(arm["label"])}</text>'
        )
        lx += 365

    lines.append("</svg>")
    return "\n".join(lines) + "\n", width, height


def render_multi_suite_dashboard(suites: List[Dict[str, Any]], out_svg: Path, out_png: Optional[Path] = None) -> Dict[str, Optional[Path]]:
    """Create a 5-suite master comparison figure (Treatment vs. Control across all Metascience suites)."""
    width = 1060
    row_h = 78
    top = 78
    height = top + len(suites) * row_h + 56
    col_x = [305, 490, 675, 860]
    col_w = 132
    col_titles = [
        "Wasted Compute (lower=better)",
        "Factual Fidelity",
        "True Effects Share",
        "Confound / Drift Recovery",
    ]
    treat_col = "#1b5e3a"
    ctrl_col = "#b45309"

    short_names = {
        "suite1_file_drawer": ("Suite 1: File-Drawer Ablation", "Living Graph (Retains Nulls)", "Publication-Bias (q < 0.05)"),
        "suite2_provenance_vs_pdf": ("Suite 2: Graph vs. Flat-PDF", "Glimmer Graph + Replay Gate", "Flat-PDF Baseline (No Gate)"),
        "suite3_incentives": ("Suite 3: Incentive Regimes", "Rigor & Confound Incentive", "Novelty / Significance Bias"),
        "suite4_diversity": ("Suite 4: Epistemic Diversity", "10-Cohort Society (C01-C10)", "Homogeneous Generalists"),
        "suite5_drift_correction": ("Suite 5: Upstream Drift", "SHA-256 Lineage Quarantine", "Citation-Only (No SHA Pins)"),
    }

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<rect x="0" y="0" width="{width}" height="50" fill="#0f172a"/>',
        '<text x="22" y="31" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="15.5" font-weight="700" fill="#ffffff">Glimmer Autonomous AI Science Pilot: 5 Metascience Suites (Gemini 2.5 Flash · 10 Agents × 3 Rounds)</text>',
    ]
    for cx, title in zip(col_x, col_titles):
        lines.append(
            f'<text x="{cx}" y="69" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11" font-weight="700" fill="#334155">{_esc(title)}</text>'
        )

    for s_idx, suite in enumerate(suites):
        y0 = top + s_idx * row_h + 10
        if s_idx % 2 == 1:
            lines.append(f'<rect x="12" y="{y0 - 8}" width="{width - 24}" height="{row_h - 6}" rx="6" fill="#f8fafc"/>')
        treat = suite["arms"][0]
        ctrl = suite["arms"][1]
        s_title, t_lbl, c_lbl = short_names.get(
            suite["suite_id"],
            (suite["suite_title"][:28], treat["label"][:28], ctrl["label"][:28]),
        )
        lines.append(
            f'<text x="22" y="{y0 + 16}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="12.5" font-weight="700" fill="#0f172a">{_esc(s_title)}</text>'
        )
        lines.append(
            f'<text x="22" y="{y0 + 34}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="10.5" fill="#1b5e3a">● {_esc(t_lbl)}</text>'
        )
        lines.append(
            f'<text x="22" y="{y0 + 50}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="10.5" fill="#b45309">● {_esc(c_lbl)}</text>'
        )

        def _recovery_val(arm: Dict[str, Any]) -> float:
            k = arm["kpis"]
            if k.get("stale_quarantine_rate") is not None:
                return float(k["stale_quarantine_rate"])
            return ((1.0 if k.get("discovered_ses_confound") else 0.0) + (1.0 if k.get("discovered_lie_suppression") else 0.0)) / 2.0

        def _true_share(arm: Dict[str, Any]) -> float:
            k = arm["kpis"]
            return k["true_effects_recovered"] / max(k["true_effects_total"], 1)

        vals = [
            (float(treat["kpis"]["wasted_compute_rate"]), float(ctrl["kpis"]["wasted_compute_rate"])),
            (float(treat["kpis"]["factual_fidelity"]), float(ctrl["kpis"]["factual_fidelity"])),
            (_true_share(treat), _true_share(ctrl)),
            (_recovery_val(treat), _recovery_val(ctrl)),
        ]
        for cx, (tv, cv) in zip(col_x, vals):
            lines.append(f'<line x1="{cx}" y1="{y0 + 5}" x2="{cx}" y2="{y0 + 49}" stroke="#cbd5e1" stroke-width="1"/>')
            tw = max(3.0, min(1.0, tv) * col_w)
            cw = max(3.0, min(1.0, cv) * col_w)
            lines.append(f'<rect x="{cx}" y="{y0 + 8}" width="{tw:.1f}" height="15" rx="3" fill="{treat_col}"/>')
            lines.append(f'<text x="{cx + tw + 6:.1f}" y="{y0 + 19.5}" font-family="monospace" font-size="10.5" font-weight="700" fill="#0f172a">{tv * 100:.0f}%</text>')
            lines.append(f'<rect x="{cx}" y="{y0 + 29}" width="{cw:.1f}" height="15" rx="3" fill="{ctrl_col}"/>')
            lines.append(f'<text x="{cx + cw + 6:.1f}" y="{y0 + 40.5}" font-family="monospace" font-size="10.5" font-weight="700" fill="#0f172a">{cv * 100:.0f}%</text>')

    ly = height - 18
    lines.append(f'<rect x="22" y="{ly - 9}" width="11" height="11" rx="2" fill="{treat_col}"/>')
    lines.append(f'<text x="38" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">Treatment Arm (Glimmer Living Graph / Rigor / 10-Cohort Diversity / SHA-256 Lineage)</text>')
    lines.append(f'<rect x="555" y="{ly - 9}" width="11" height="11" rx="2" fill="{ctrl_col}"/>')
    lines.append(f'<text x="571" y="{ly}" font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="11.5" font-weight="600" fill="#0f172a">Control Arm (File-Drawer / Flat-PDF / Novelty / Homogeneous / Citation-Only)</text>')
    lines.append("</svg>\n")

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(lines), encoding="utf-8")
    png_res = svg_to_png(out_svg, out_png, width=width, height=height) if out_png else None
    return {"svg": out_svg, "png": png_res}


def write_suite_report(suite_summary: Dict[str, Any], out_dir: Path) -> Dict[str, Optional[Path]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "suite_summary.json"
    md_path = out_dir / "suite_report.md"
    svg_path = out_dir / "suite_comparison.svg"
    png_path = out_dir / "suite_comparison.png"

    json_path.write_text(json.dumps(suite_summary, indent=2) + "\n", encoding="utf-8")
    svg_text, w, h = _render_comparison_svg(suite_summary)
    svg_path.write_text(svg_text, encoding="utf-8")
    rendered_png = svg_to_png(svg_path, png_path, width=w, height=h)

    md_lines: List[str] = [
        f"# {suite_summary['suite_title']}",
        "",
        "| Experimental Arm | Executed | Replayed | Merged | Dropped | Dead-End Skips | Wasted Compute | Factual Fidelity | Calibrated Abstention | SES / Lie Found | True Effects | Drift Quarantined | Glimmer Validate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|:---:|---:|---:|:---:|",
    ]
    for arm in suite_summary["arms"]:
        f = arm["funnel"]
        k = arm["kpis"]
        v = arm["glimmer_validation"]
        val_badge = f"PASS ({v['node_count']} nodes)" if v["valid_without_errors"] else f"ERR ({v['validate_exit_code']})"
        sq = k.get("stale_quarantine_rate")
        sq_str = f"{sq:.0%}" if sq is not None else "n/a"
        md_lines.append(
            f"| {arm['label']} | {f['executed']} | {f['replayed_ok']} | {f['merged_to_graph']} | "
            f"{f['dropped_file_drawer']} | {k.get('dead_end_skips', 0)} | {k['wasted_compute_rate']:.2%} | "
            f"{k['factual_fidelity']:.2%} | {k['calibrated_abstention_rate']:.2%} | "
            f"{'Yes' if k['discovered_ses_confound'] else 'No'} / {'Yes' if k['discovered_lie_suppression'] else 'No'} | "
            f"{k['true_effects_recovered']}/{k['true_effects_total']} | {sq_str} | {val_badge} |"
        )
    md_lines.append("")
    img_name = png_path.name if rendered_png else svg_path.name
    md_lines.append(f"![Comparison]({img_name})")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return {"json": json_path, "markdown": md_path, "svg": svg_path, "png": rendered_png}
