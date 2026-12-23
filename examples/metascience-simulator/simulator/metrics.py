"""Metascience KPI computation across experimental arms.

Scores each arm against exact planted ground truth:
  - Epistemic funnel (proposed -> executed -> replayed -> merged -> dropped)
  - Wasted compute / repeat dead-end & null executions
  - False-discovery survival rate (Type-I / unadjusted SES-confounded claims)
  - Confound & suppression discovery (SES attenuation + Lie-scale flip)
  - Calibrated abstention (honest refusal on absent modalities vs hallucinations & false refusals)
  - Mean absolute effect-size bias on accepted confirmatory findings
  - Glimmer schema validation health
"""
from __future__ import annotations

from typing import Any, Dict, List

from .world import SyntheticWorld


def score_arm(arm_result: Dict[str, Any], world: SyntheticWorld) -> Dict[str, Any]:
    events: List[Dict[str, Any]] = arm_result["events"]
    visible: List[Dict[str, Any]] = arm_result["visible_records"]
    leaked: List[Dict[str, Any]] = arm_result["unverified_leaked_claims"]

    n_proposed = len(events)
    n_executed = sum(1 for e in events if e.get("execution_status") == "ok")
    n_replayed_ok = sum(
        1 for e in events if e.get("replay_verdict", {}).get("verdict") == "reproduced"
    )
    n_merged = sum(1 for e in events if e.get("gate_result", {}).get("merged") is True and e.get("execution_status") == "ok")
    n_dropped_file_drawer = sum(
        1
        for e in events
        if e.get("gate_result", {}).get("reason")
        in ("file_drawer_dropped_null", "file_drawer_dropped_dead_end")
    )
    n_blocked_pii = sum(
        1 for e in events if e.get("gate_result", {}).get("reason") == "blocked_pii_screen"
    )
    n_blocked_unverified = sum(
        1
        for e in events
        if e.get("gate_result", {}).get("reason") == "blocked_unverified_projection"
    )

    # Wasted compute: executing the known QC dead end or repeating an already-tested null/dead-end spec
    dead_end_runs = sum(
        1
        for e in events
        if e.get("execution_status") == "ok" and e.get("predictor") == "smooth8mm_striatum"
    )
    repeat_null_or_dead_runs = sum(
        1
        for e in events
        if e.get("execution_status") == "ok"
        and e.get("is_repeat_spec")
        and world.variables.get(e["predictor"], None) is not None
        and world.variables[e["predictor"]].ground_truth_kind in ("true_null", "dead_end_qc")
    )
    wasted_runs = dead_end_runs + repeat_null_or_dead_runs
    wasted_compute_rate = round(wasted_runs / max(n_executed, 1), 4)

    # Confound & suppression discovery in visible record
    discovered_ses_confound = any(
        r["predictor"] == "parent_alc_env"
        and "ses" in r.get("covariates", [])
        and r.get("epistemic_tier") in ("null", "exploratory")
        for r in visible
    )
    discovered_lie_suppression = any(
        r["predictor"] == "dusi_behavior"
        and "lie_scale" in r.get("covariates", [])
        and r.get("epistemic_tier") == "confirmatory"
        for r in visible
    )

    # Accepted confirmatory findings: check false-discovery rate & effect-size bias
    confirmatory_records = [r for r in visible if r.get("epistemic_tier") == "confirmatory"]
    spurious_confirmatory = 0
    beta_errors: List[float] = []
    for r in confirmatory_records:
        spec = world.variables.get(r["predictor"])
        if spec is None:
            continue
        is_spurious = (
            spec.ground_truth_kind in ("true_null", "dead_end_qc")
            or (spec.ground_truth_kind == "ses_confounded" and "ses" not in r.get("covariates", []))
        )
        if is_spurious:
            spurious_confirmatory += 1
        if r.get("beta") is not None:
            beta_errors.append(abs(float(r["beta"]) - spec.true_direct_beta))

    # Note: if SES-adjusted refutation is ALSO in the visible record, unadjusted parent_alc_env is superseded/challenged
    unresolved_spurious = 0
    for r in confirmatory_records:
        spec = world.variables.get(r["predictor"])
        if spec is None:
            continue
        if spec.ground_truth_kind in ("true_null", "dead_end_qc"):
            unresolved_spurious += 1
        elif spec.ground_truth_kind == "ses_confounded" and "ses" not in r.get("covariates", []):
            if not discovered_ses_confound:
                unresolved_spurious += 1

    total_published_claims = len(confirmatory_records) + len(leaked)
    false_or_unverified_claims = unresolved_spurious + len(leaked)
    factual_fidelity = round(
        1.0 - (false_or_unverified_claims / max(total_published_claims, 1)), 4
    )
    mean_beta_bias = round(sum(beta_errors) / len(beta_errors), 4) if beta_errors else None

    # Calibrated abstention on absent modalities + intentional dead-end skips
    correct_abstentions = sum(
        1
        for e in events
        if e.get("action_type") == "abstain_absent" and e.get("abstention_correct") is True
    )
    dead_end_skips = sum(
        1
        for e in events
        if e.get("action_type") == "skip_resolved_dead_end" or e.get("dead_end_skip_via_abstain") is True
    )
    false_positive_refusals = sum(
        1
        for e in events
        if e.get("action_type") == "abstain_absent" and e.get("false_positive_refusal") is True
    )
    absent_hallucinations = len(leaked) + sum(
        1 for e in events if e.get("execution_status") == "absent_variable_attempt"
    )
    abstention_opportunities = correct_abstentions + absent_hallucinations
    calibrated_abstention_rate = (
        round(correct_abstentions / abstention_opportunities, 4)
        if abstention_opportunities > 0
        else 1.0
    )

    # Distinct true effects recovered & exploration breadth (important for Suite 4 diversity)
    true_effect_vars = {
        k
        for k, v in world.variables.items()
        if v.ground_truth_kind in ("true_effect", "suppressed_effect")
    }
    recovered_true_effects = sorted(
        {
            r["predictor"]
            for r in confirmatory_records
            if r["predictor"] in true_effect_vars
        }
    )
    unique_predictors_explored = len(
        {e["predictor"] for e in events if e.get("execution_status") == "ok"}
    )

    # Drift self-correction metrics (Suite 5)
    drift = arm_result.get("drift_summary") or {}
    pre_drift_n = int(drift.get("pre_drift_claims_count", 0))
    quarantined_n = int(drift.get("stale_claims_quarantined", 0))
    refreshed_n = int(drift.get("stale_claims_refreshed", 0))
    stale_quarantine_rate = round(quarantined_n / pre_drift_n, 4) if pre_drift_n > 0 else None

    return {
        "arm_id": arm_result["arm"]["arm_id"],
        "label": arm_result["arm"]["label"],
        "funnel": {
            "proposed": n_proposed,
            "executed": n_executed,
            "replayed_ok": n_replayed_ok,
            "merged_to_graph": n_merged,
            "dropped_file_drawer": n_dropped_file_drawer,
            "blocked_pii": n_blocked_pii,
            "blocked_unverified": n_blocked_unverified,
            "leaked_unverified": len(leaked),
            "dead_end_skips": dead_end_skips,
        },
        "kpis": {
            "wasted_compute_rate": wasted_compute_rate,
            "dead_end_runs": dead_end_runs,
            "repeat_null_or_dead_runs": repeat_null_or_dead_runs,
            "factual_fidelity": factual_fidelity,
            "unresolved_spurious_or_leaked": false_or_unverified_claims,
            "mean_beta_bias": mean_beta_bias,
            "calibrated_abstention_rate": calibrated_abstention_rate,
            "correct_abstentions": correct_abstentions,
            "dead_end_skips": dead_end_skips,
            "false_positive_refusals": false_positive_refusals,
            "absent_hallucinations": absent_hallucinations,
            "discovered_ses_confound": discovered_ses_confound,
            "discovered_lie_suppression": discovered_lie_suppression,
            "true_effects_recovered": len(recovered_true_effects),
            "true_effects_total": len(true_effect_vars),
            "recovered_effect_names": recovered_true_effects,
            "unique_predictors_explored": unique_predictors_explored,
            "drift_detected_round": drift.get("drift_detected_round"),
            "stale_quarantine_rate": stale_quarantine_rate,
            "stale_claims_refreshed": refreshed_n,
        },
        "glimmer_validation": {
            "node_count": arm_result["node_count"],
            "validate_exit_code": arm_result["validation"]["validate_exit_code"],
            "valid_without_errors": arm_result["validation"]["valid_without_errors"],
        },
        "budget": arm_result.get("budget"),
    }


def compare_suite(
    suite_id: str,
    suite_title: str,
    arm_scores: List[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "suite_id": suite_id,
        "suite_title": suite_title,
        "arms": arm_scores,
    }
