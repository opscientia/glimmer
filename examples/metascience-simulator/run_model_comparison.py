#!/usr/bin/env python3
"""Run 3-tier Vertex AI model comparison across Synthetic Suites 1-2 + Live Empirical ADS Substrate.

Models compared :
  1. gemini-2.5-flash        (us-central1)
  2. gemini-3-flash-preview  (global)
  3. gemini-3.1-pro-preview  (global)

Hard budget protection: persistent ledger in runs/budget_ledger.json capped strictly at $300.00 USD.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

SIM_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM_ROOT))

from cli import run_suite_from_config  # noqa: E402
from simulator.agent_backend import (  # noqa: E402
    BudgetGuard,
    HARD_GLOBAL_SPEND_CAP_USD,
    TAPAIStudioBackend,
    VertexAIBackend,
)
from simulator.live_empirical import run_live_empirical_ads_arm  # noqa: E402


MODEL_LADDER = [
    ("gemini-2.5-flash", "us-central1", "vertex"),
    ("gemini-3-flash-preview", "global", "vertex"),
    ("gemini-3.1-pro-preview", "global", "vertex"),
    ("gemini-4-neon", "tap-aistudio", "tap_aistudio"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="3-Model Ladder + Live Empirical ADS Benchmark")
    parser.add_argument("--gcp-project", default=os.environ.get("GCP_PROJECT", ""))
    parser.add_argument("--run-cap-usd", type=float, default=40.0)
    parser.add_argument("--output-dir", default=str(SIM_ROOT / "runs" / "model_comparison"))
    parser.add_argument("--only-models", default="", help="Comma-separated subset of model IDs")
    args = parser.parse_args()

    out_root = Path(args.output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    ledger_path = SIM_ROOT / "runs" / "budget_ledger.json"

    allowed = {m.strip() for m in args.only_models.split(",") if m.strip()}
    models = [pair for pair in MODEL_LADDER if (not allowed or pair[0] in allowed)]

    results: Dict[str, Any] = {
        "gcp_project": args.gcp_project,
        "models": [],
    }

    for model_id, location, backend_mode in models:
        print(f"\n================ MODEL: {model_id} ({location} / {backend_mode}) ================", flush=True)
        model_dir = out_root / model_id.replace(".", "_")

        # 1. Synthetic Suite 1 (File-Drawer Ablation)
        s1_summary_path = model_dir / f"suite1_file_drawer_{backend_mode}" / "suite_summary.json"
        if s1_summary_path.is_file():
            print(f"  -> Reusing cached Synthetic Suite 1 ({model_id})", flush=True)
            s1_summary = json.loads(s1_summary_path.read_text(encoding="utf-8"))
        else:
            print(f"  -> Running Synthetic Suite 1 ({model_id})...", flush=True)
            s1_summary = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite1_file_drawer.yaml",
                mode=backend_mode,
                output_dir=model_dir,
                model=model_id,
                gcp_project=args.gcp_project,
                gcp_location=location,
                n_agents_override=10,
                n_rounds_override=3,
                run_cap_usd_override=args.run_cap_usd,
                ledger_path=ledger_path,
            )["summary"]

        # 2. Synthetic Suite 2 (Glimmer Provenance-Gated Graph vs. Flat-PDF Baseline)
        s2_summary_path = model_dir / f"suite2_provenance_vs_pdf_{backend_mode}" / "suite_summary.json"
        if s2_summary_path.is_file():
            print(f"  -> Reusing cached Synthetic Suite 2 ({model_id})", flush=True)
            s2_summary = json.loads(s2_summary_path.read_text(encoding="utf-8"))
        else:
            print(f"  -> Running Synthetic Suite 2 ({model_id})...", flush=True)
            s2_summary = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite2_provenance_vs_pdf.yaml",
                mode=backend_mode,
                output_dir=model_dir,
                model=model_id,
                gcp_project=args.gcp_project,
                gcp_location=location,
                n_agents_override=10,
                n_rounds_override=3,
                run_cap_usd_override=args.run_cap_usd,
                ledger_path=ledger_path,
            )["summary"]

        # 3. Live Empirical ADS Longitudinal Neuroimaging Substrate (Glimmer Graph vs. Flat-PDF)
        ads_dir = model_dir / "live_empirical_ads"
        ads_summary_path = ads_dir / "ads_summary.json"
        if ads_summary_path.is_file():
            print(f"  -> Reusing cached Live Empirical ADS Substrate ({model_id})", flush=True)
            ads_summary = json.loads(ads_summary_path.read_text(encoding="utf-8"))
        else:
            print(f"  -> Running Live Empirical ADS Substrate ({model_id})...", flush=True)
            guard = BudgetGuard(
                ledger_path=ledger_path,
                per_run_cap_usd=args.run_cap_usd,
                global_cap_usd=HARD_GLOBAL_SPEND_CAP_USD,
            )
            if backend_mode == "tap_aistudio":
                backend = TAPAIStudioBackend(budget_guard=guard, model=model_id)
            else:
                backend = VertexAIBackend(
                    budget_guard=guard,
                    model=model_id,
                    project=args.gcp_project,
                    location=location,
                )
            ads_glimmer = run_live_empirical_ads_arm(
                arm_id="ads_glimmer_graph",
                label="ADS Live Glimmer Graph + Replay Gate",
                substrate_mode="glimmer",
                backend=backend,
                output_dir=ads_dir,
                n_rounds=3,
                budget_guard=guard,
            )
            ads_pdf = run_live_empirical_ads_arm(
                arm_id="ads_flat_pdf",
                label="ADS Static Manuscript Baseline (No Gate)",
                substrate_mode="flat_pdf",
                backend=backend,
                output_dir=ads_dir,
                n_rounds=3,
                budget_guard=guard,
            )
            ads_summary = {
                "suite_id": "live_empirical_ads",
                "suite_title": f"Live Empirical ADS Substrate ({model_id})",
                "arms": [ads_glimmer, ads_pdf],
            }
            ads_dir.mkdir(parents=True, exist_ok=True)
            ads_summary_path.write_text(json.dumps(ads_summary, indent=2) + "\n", encoding="utf-8")

        entry = {
            "model_id": model_id,
            "location": location,
            "suite1_file_drawer": s1_summary,
            "suite2_provenance_vs_pdf": s2_summary,
            "live_empirical_ads": ads_summary,
            "cumulative_budget": json.loads(ledger_path.read_text(encoding="utf-8")),
        }
        results["models"].append(entry)
        # Checkpoint after every model so partial results are always saved!
        (out_root / "model_comparison_summary.json").write_text(
            json.dumps(results, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"  [DONE {model_id}] cumulative spend: ${entry['cumulative_budget']['cumulative_spend_usd']:.4f}",
            flush=True,
        )

    print("\nALL MODELS COMPLETE ->", out_root / "model_comparison_summary.json", flush=True)


if __name__ == "__main__":
    main()
