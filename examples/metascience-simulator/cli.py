#!/usr/bin/env python3
"""CLI entrypoint for the Glimmer Autonomous AI Science Simulator.

Examples:
  # Zero-cost deterministic validation of Suite 1 & Suite 2 (10 agents x 3 rounds)
  python3 cli.py run --config configs/suite1_file_drawer.yaml --mode mock
  python3 cli.py run --config configs/suite2_provenance_vs_pdf.yaml --mode mock

  # Live GCP Vertex AI pilot (hard $300 global spend cap, $25 per-run default cap)
  python3 cli.py run --config configs/suite1_file_drawer.yaml --mode vertex \\
      --model gemini-2.5-flash --gcp-project YOUR_GCP_PROJECT --run-cap-usd 25
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

SIM_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SIM_ROOT))

from simulator.agent_backend import (  # noqa: E402
    BudgetGuard,
    DeterministicMockAgent,
    HARD_GLOBAL_SPEND_CAP_USD,
    TAPAIStudioBackend,
    VertexAIBackend,
)
from simulator.loop import ArmConfig, run_arm  # noqa: E402
from simulator.metrics import compare_suite, score_arm  # noqa: E402
from simulator.report import write_suite_report  # noqa: E402
from simulator.world import generate_synthetic_world  # noqa: E402


def run_suite_from_config(
    config_path: Path,
    mode: str = "mock",
    output_dir: Path = SIM_ROOT / "runs",
    model: str = "gemini-2.5-flash",
    gcp_project: str = "",
    gcp_location: str = "us-central1",
    n_agents_override: int = 0,
    n_rounds_override: int = 0,
    run_cap_usd_override: float = 0.0,
    ledger_path: Path | None = None,
) -> Dict[str, Any]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    suite_id = cfg["suite_id"]
    suite_title = cfg["suite_title"]
    world_cfg = cfg.get("world", {})
    sim_cfg = cfg.get("simulation", {})
    budget_cfg = cfg.get("budget", {})

    n_agents = n_agents_override or int(sim_cfg.get("n_agents", 10))
    n_rounds = n_rounds_override or int(sim_cfg.get("n_rounds", 3))
    per_run_cap = run_cap_usd_override or float(budget_cfg.get("per_run_cap_usd", 25.0))
    global_cap = min(float(budget_cfg.get("global_cap_usd", HARD_GLOBAL_SPEND_CAP_USD)), HARD_GLOBAL_SPEND_CAP_USD)

    suite_out = output_dir / f"{suite_id}_{mode}"
    world = generate_synthetic_world(
        output_dir=suite_out / "world",
        seed=int(world_cfg.get("seed", 2027)),
        n_subjects=int(world_cfg.get("n_subjects", 180)),
        world_id=str(world_cfg.get("world_id", "synth-neurodev-v1")),
    )

    actual_ledger = ledger_path or (output_dir / "budget_ledger.json")
    budget_guard = BudgetGuard(
        ledger_path=actual_ledger,
        per_run_cap_usd=per_run_cap,
        global_cap_usd=global_cap,
    )

    if mode == "vertex":
        backend = VertexAIBackend(
            budget_guard=budget_guard,
            model=model,
            project=gcp_project or None,
            location=gcp_location,
        )
    elif mode == "tap_aistudio":
        backend = TAPAIStudioBackend(
            budget_guard=budget_guard,
            model=model,
        )
    elif mode == "mock":
        backend = DeterministicMockAgent(seed=int(world_cfg.get("seed", 2027)))
    else:
        raise ValueError(f"Unknown mode: {mode} (expected 'mock', 'vertex', or 'tap_aistudio')")

    arm_scores: List[Dict[str, Any]] = []
    for raw_arm in cfg["arms"]:
        arm_cfg = ArmConfig(**raw_arm)
        arm_res = run_arm(
            arm=arm_cfg,
            world=world,
            backend=backend,
            output_dir=suite_out,
            n_agents=n_agents,
            n_rounds=n_rounds,
            budget_guard=budget_guard if mode in ("vertex", "tap_aistudio") else None,
        )
        arm_scores.append(score_arm(arm_res, world))

    summary = compare_suite(suite_id, suite_title, arm_scores)
    paths = write_suite_report(summary, suite_out)
    return {"summary": summary, "paths": {k: str(v) for k, v in paths.items()}, "out_dir": str(suite_out)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Glimmer Autonomous AI Science Simulator")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Run a metascience experimental suite")
    run_p.add_argument("--config", required=True, help="Path to suite YAML config")
    run_p.add_argument("--mode", choices=("mock", "vertex", "tap_aistudio"), default="mock")
    run_p.add_argument("--output-dir", default=str(SIM_ROOT / "runs"))
    run_p.add_argument("--model", default="gemini-2.5-flash", help="Vertex AI Gemini model id")
    run_p.add_argument("--gcp-project", default="", help="GCP project id (or GOOGLE_CLOUD_PROJECT)")
    run_p.add_argument("--gcp-location", default="us-central1", help="Vertex AI region")
    run_p.add_argument("--agents", type=int, default=0, help="Override agent count (e.g. 10 or 100)")
    run_p.add_argument("--rounds", type=int, default=0, help="Override round count (e.g. 3)")
    run_p.add_argument(
        "--run-cap-usd",
        type=float,
        default=0.0,
        help=f"Per-run spend cap in USD (hard global ceiling=${HARD_GLOBAL_SPEND_CAP_USD:.0f})",
    )

    args = parser.parse_args()
    if args.cmd == "run":
        result = run_suite_from_config(
            config_path=Path(args.config),
            mode=args.mode,
            output_dir=Path(args.output_dir),
            model=args.model,
            gcp_project=args.gcp_project,
            gcp_location=args.gcp_location,
            n_agents_override=args.agents,
            n_rounds_override=args.rounds,
            run_cap_usd_override=args.run_cap_usd,
        )
        print(json.dumps(result["summary"], indent=2))
        print("\nReport written to:", result["paths"]["markdown"])


if __name__ == "__main__":
    main()
