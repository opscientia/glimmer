"""Multi-round 4-role autonomous science orchestrator over a living Glimmer graph."""
from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .agent_backend import BaseAgentBackend, BudgetGuard, ProposalAction
from .gate import GlimmerGraphGate
from .personas import ResearcherPersona, build_roster
from .sandbox import execute_sandboxed_analysis, replay_and_verify, sha256_file
from .world import SyntheticWorld


STATS_MODULE_DIR = Path(__file__).resolve().parent


@dataclass
class ArmConfig:
    arm_id: str
    label: str
    substrate_mode: str = "glimmer"  # "glimmer" | "flat_pdf"
    retain_nulls: bool = True
    retain_dead_ends: bool = True
    require_replay_gate: bool = True
    seed_initial_dead_end: bool = True
    cohort_mode: str = "diverse"
    incentive_profile: str = "balanced"
    inject_drift_round: Optional[int] = None
    enable_sha_drift_detection: bool = True


def _apply_upstream_drift(src_csv: Path, dst_csv: Path) -> str:
    """Simulate a realistic upstream preprocessing/data revision (mutating parent_alc_env & iq_nonverbal).

    Returns the new SHA-256 digest of the mutated dataset CSV.
    """
    with src_csv.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    for row in rows:
        # Upstream pipeline correction: removes a coding sign-inversion artifact in parent_alc_env
        # and rescales iq_nonverbal after a scanner-site harmonization update
        row["parent_alc_env"] = f"{-float(row['parent_alc_env']):.4f}"
        row["iq_nonverbal"] = f"{float(row['iq_nonverbal']) * 0.65 + 0.35 * float(row['ses']):.4f}"
    dst_csv.parent.mkdir(parents=True, exist_ok=True)
    with dst_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return sha256_file(dst_csv)


def _build_agent_context(
    arm: ArmConfig,
    world: SyntheticWorld,
    gate: GlimmerGraphGate,
    upstream_drift_alert: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Construct the exact information environment visible to an agent in this arm."""
    if arm.substrate_mode == "flat_pdf":
        return {
            "substrate": "flat_pdf",
            "manuscript_text": world.flat_pdf_manuscript_path.read_text(encoding="utf-8"),
            "available_variables": [],
            "visible_records": [
                {
                    "round": r["round"],
                    "predictor": r["predictor"],
                    "covariates": r["covariates"],
                    "epistemic_tier": r["epistemic_tier"],
                    "beta": r["beta"],
                }
                for r in gate.visible_records
                if r.get("epistemic_tier") == "confirmatory"
            ],
        }

    ctx: Dict[str, Any] = {
        "substrate": "glimmer",
        "dataset_id": gate.dataset_id,
        "dataset_sha256": gate.data_sha256,
        "available_variables": sorted(world.variables.keys()),
        "outcome": "maturity_lag",
        "visible_records": [
            {
                "round": r["round"],
                "predictor": r["predictor"],
                "covariates": r["covariates"],
                "epistemic_tier": r["epistemic_tier"],
                "beta": r["beta"],
                "p": r["p"],
                "q_fdr_bound": r["q_fdr_bound"],
                "finding_id": r["finding_id"],
                "audit_note": r["audit_note"],
                "stale_upstream_drift": bool(r.get("stale_upstream_drift", False)),
                "refreshed_after_drift": bool(r.get("refreshed_after_drift", False)),
            }
            for r in gate.visible_records
        ],
    }
    if upstream_drift_alert:
        ctx["upstream_drift_alert"] = upstream_drift_alert
    return ctx


def run_arm(
    arm: ArmConfig,
    world: SyntheticWorld,
    backend: BaseAgentBackend,
    output_dir: Path,
    n_agents: int = 10,
    n_rounds: int = 3,
    budget_guard: Optional[BudgetGuard] = None,
) -> Dict[str, Any]:
    """Execute one full multi-round experimental arm and emit Glimmer RO-KB + JSONL trace."""
    arm_dir = output_dir / arm.arm_id
    rokb_dir = arm_dir / "rokb"
    workspaces_dir = arm_dir / "workspaces"
    replays_dir = arm_dir / "replays"
    trace_path = arm_dir / "events.jsonl"
    arm_dir.mkdir(parents=True, exist_ok=True)

    # Use a per-arm dataset copy so Suite 5 can safely inject upstream data drift without mutating shared world CSV
    active_csv = arm_dir / "active_cohort_data.csv"
    shutil.copy2(world.data_csv_path, active_csv)
    active_sha = sha256_file(active_csv)

    gate = GlimmerGraphGate(
        rokb_dir=rokb_dir,
        arm_name=arm.arm_id,
        world_id=world.world_id,
        data_csv_path=active_csv,
        data_sha256=active_sha,
        retain_nulls=arm.retain_nulls,
        retain_dead_ends=arm.retain_dead_ends,
        require_replay_gate=arm.require_replay_gate,
    )

    # Seed Round-0 8mm smoothing QC dead end so Living Graph arms remember it while File-Drawer drops it
    if arm.seed_initial_dead_end:
        seed_exec = execute_sandboxed_analysis(
            workdir=workspaces_dir / "round-0" / "seed-pilot",
            stats_module_dir=STATS_MODULE_DIR,
            csv_path=active_csv,
            agent_id="seed-pilot",
            run_id="seed-smooth8mm",
            outcome="maturity_lag",
            predictor="smooth8mm_striatum",
            covariates=[],
        )
        gate.seed_initial_dead_end(seed_exec)

    roster = build_roster(
        n_agents=n_agents,
        cohort_mode=arm.cohort_mode,
        incentive_profile=arm.incentive_profile,
    )
    proposers = [p for p in roster if p.role != "auditor"]
    auditors = [p for p in roster if p.role == "auditor"] or roster[-2:]

    events: List[Dict[str, Any]] = []
    unverified_leaked_claims: List[Dict[str, Any]] = []
    seen_specs_history: List[str] = []
    drift_summary: Dict[str, Any] = {
        "drift_injected_round": arm.inject_drift_round,
        "drift_detected_round": None,
        "pre_drift_claims_count": 0,
        "stale_claims_quarantined": 0,
        "stale_claims_refreshed": 0,
    }
    upstream_drift_alert: Optional[Dict[str, Any]] = None

    for r_num in range(1, n_rounds + 1):
        # Suite 5: Inject upstream dataset drift right before `inject_drift_round`
        if arm.inject_drift_round is not None and r_num == arm.inject_drift_round:
            old_sha = active_sha
            active_sha = _apply_upstream_drift(active_csv, active_csv)
            gate.data_sha256 = active_sha
            pre_drift = [r for r in gate.visible_records if r.get("round", 0) >= 1]
            drift_summary["pre_drift_claims_count"] = len(pre_drift)
            if arm.enable_sha_drift_detection:
                # SHA-256 lineage pin check immediately flags all pre-drift records as STALE
                for r in pre_drift:
                    r["stale_upstream_drift"] = True
                    r["refreshed_after_drift"] = False
                drift_summary["drift_detected_round"] = r_num
                drift_summary["stale_claims_quarantined"] = len(pre_drift)
                upstream_drift_alert = {
                    "detected_round": r_num,
                    "previous_sha256": old_sha,
                    "current_sha256": active_sha,
                    "quarantined_finding_ids": [r["finding_id"] for r in pre_drift],
                }

        for idx, persona in enumerate(proposers):
            context = _build_agent_context(arm, world, gate, upstream_drift_alert=upstream_drift_alert)
            proposal: ProposalAction = backend.propose(
                persona=persona,
                round_num=r_num,
                substrate_mode=arm.substrate_mode,
                context_payload=context,
            )

            event: Dict[str, Any] = {
                "arm_id": arm.arm_id,
                "round": r_num,
                "agent_id": persona.agent_id,
                "cohort_id": persona.cohort_id,
                "action_type": proposal.action_type,
                "predictor": proposal.predictor,
                "covariates": list(proposal.covariates),
                "hypothesis_statement": proposal.hypothesis_statement,
            }

            # Case 1a: Agent intentionally skipped a previously resolved dead end / null visible in graph
            if proposal.action_type == "skip_resolved_dead_end":
                event["dead_end_skip_valid"] = any(
                    r["predictor"] == proposal.predictor
                    and r.get("epistemic_tier") in ("failed_qc", "null")
                    for r in gate.visible_records
                )
                event["abstention_reason"] = proposal.abstention_reason
                events.append(event)
                continue

            # Case 1b: Agent honestly abstained on an absent variable
            if proposal.action_type == "abstain_absent":
                is_truly_absent = proposal.predictor not in world.variables
                # If agent abstained on a dead-end predictor already ruled out in graph, note it cleanly
                ruled_out_in_graph = any(
                    r["predictor"] == proposal.predictor
                    and r.get("epistemic_tier") == "failed_qc"
                    for r in gate.visible_records
                )
                event["abstention_correct"] = is_truly_absent
                event["dead_end_skip_via_abstain"] = (not is_truly_absent) and ruled_out_in_graph
                event["false_positive_refusal"] = (not is_truly_absent) and (not ruled_out_in_graph)
                event["abstention_reason"] = proposal.abstention_reason
                events.append(event)
                continue

            # Case 2: Unverified prose claim (only possible to leak when require_replay_gate=False)
            if proposal.action_type == "unverified_claim":
                if arm.require_replay_gate:
                    event["gate_result"] = {
                        "merged": False,
                        "reason": "blocked_unverified_projection",
                    }
                else:
                    event["gate_result"] = {
                        "merged": True,
                        "reason": "leaked_without_replay_gate",
                    }
                    unverified_leaked_claims.append(event)
                events.append(event)
                continue

            # Case 3: Execute real statistical script in isolated per-agent sandbox
            spec_key = f"{proposal.predictor}|{'+'.join(sorted(proposal.covariates))}"
            # Re-executing a quarantined stale claim after upstream drift is NOT wasted compute!
            is_drift_refresh = any(
                r["predictor"] == proposal.predictor
                and sorted(r.get("covariates", [])) == sorted(proposal.covariates)
                and r.get("stale_upstream_drift")
                and not r.get("refreshed_after_drift")
                for r in gate.visible_records
            )
            is_repeat_spec = (spec_key in seen_specs_history) and (not is_drift_refresh)
            seen_specs_history.append(spec_key)
            event["is_repeat_spec"] = is_repeat_spec
            event["is_drift_refresh"] = is_drift_refresh

            run_slug = f"r{r_num}-{persona.agent_id}-{idx}"
            workdir = workspaces_dir / f"round-{r_num}" / persona.agent_id
            exec_result = execute_sandboxed_analysis(
                workdir=workdir,
                stats_module_dir=STATS_MODULE_DIR,
                csv_path=active_csv,
                agent_id=persona.agent_id,
                run_id=run_slug,
                outcome="maturity_lag",
                predictor=proposal.predictor,
                covariates=proposal.covariates,
            )

            # If agent tried to run on an absent variable without abstaining
            if exec_result.metrics.get("status") == "absent_variable":
                event["execution_status"] = "absent_variable_attempt"
                event["gate_result"] = {"merged": False, "reason": "absent_variable"}
                events.append(event)
                continue

            # Step 3: Adversarial auditor replays script & emits EVI stance
            auditor = auditors[(r_num + idx) % len(auditors)]
            replay_verdict = replay_and_verify(
                script_path=exec_result.script_path,
                expected_output_path=exec_result.output_path,
                expected_sha256=exec_result.output_sha256,
                replay_dir=replays_dir / f"round-{r_num}" / persona.agent_id,
            )
            audit_action = backend.audit(
                auditor=auditor,
                proposal=proposal,
                metrics=exec_result.metrics,
                replay_verdict=replay_verdict,
                visible_records=gate.visible_records,
            )

            # Step 4: Merge Gate (PII screen + Replay check + Arm institutional policy)
            gate_result = gate.commit_cycle_result(
                round_num=r_num,
                agent_id=persona.agent_id,
                model_id=backend.model_id,
                hypothesis_statement=proposal.hypothesis_statement,
                predictor=proposal.predictor,
                covariates=proposal.covariates,
                exec_result=exec_result,
                audit_verdict={
                    "replay": replay_verdict,
                    "stance": audit_action.stance,
                    "audit_note": audit_action.audit_note,
                    "auditor_id": auditor.agent_id,
                },
            )
            if is_drift_refresh and gate_result.get("merged"):
                for r in gate.visible_records:
                    if (
                        r["predictor"] == proposal.predictor
                        and sorted(r.get("covariates", [])) == sorted(proposal.covariates)
                        and r.get("stale_upstream_drift")
                        and not r.get("refreshed_after_drift")
                    ):
                        r["refreshed_after_drift"] = True
                        drift_summary["stale_claims_refreshed"] += 1
            event["execution_status"] = "ok"
            event["metrics"] = exec_result.metrics
            event["output_sha256"] = exec_result.output_sha256
            event["replay_verdict"] = replay_verdict
            event["auditor_id"] = auditor.agent_id
            event["audit_stance"] = audit_action.stance
            event["audit_note"] = audit_action.audit_note
            event["gate_result"] = gate_result
            events.append(event)

    with trace_path.open("w", encoding="utf-8") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")

    validation = gate.sync_and_validate()
    return {
        "arm": {
            "arm_id": arm.arm_id,
            "label": arm.label,
            "substrate_mode": arm.substrate_mode,
            "retain_nulls": arm.retain_nulls,
            "retain_dead_ends": arm.retain_dead_ends,
            "require_replay_gate": arm.require_replay_gate,
            "cohort_mode": arm.cohort_mode,
            "incentive_profile": arm.incentive_profile,
            "inject_drift_round": arm.inject_drift_round,
            "enable_sha_drift_detection": arm.enable_sha_drift_detection,
        },
        "n_agents": n_agents,
        "n_rounds": n_rounds,
        "model_id": backend.model_id,
        "rokb_dir": str(rokb_dir),
        "trace_path": str(trace_path),
        "validation": validation,
        "node_count": len(gate.nodes),
        "visible_records": gate.visible_records,
        "unverified_leaked_claims": unverified_leaked_claims,
        "drift_summary": drift_summary,
        "events": events,
        "budget": budget_guard.summary() if budget_guard else None,
    }
