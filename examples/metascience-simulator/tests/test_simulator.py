"""End-to-end deterministic tests for the Glimmer Autonomous AI Science Simulator."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SIM_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_ROOT))

from cli import run_suite_from_config  # noqa: E402
from simulator.agent_backend import BudgetExceededError, BudgetGuard  # noqa: E402
from simulator.sandbox import screen_pii_text  # noqa: E402
from simulator.world import generate_synthetic_world  # noqa: E402


class SimulatorTests(unittest.TestCase):
    def test_synthetic_world_planted_ground_truth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = generate_synthetic_world(Path(tmp) / "world", seed=2027, n_subjects=180)
            bat = world.reference_battery

            # 1. Verbal IQ survives SES control
            self.assertLess(bat["iq_verbal"]["raw"]["q_fdr"], 0.01)
            self.assertLess(bat["iq_verbal"]["adjusted"]["p"], 0.01)

            # 2. Parental alcohol environment is raw significant but attenuates to null after SES control
            self.assertLess(bat["parent_alc_env"]["raw"]["p"], 0.01)
            self.assertGreater(bat["parent_alc_env"]["adjusted"]["p"], 0.05)

            # 3. Behavioral dysregulation is raw null/weak and flips strongly positive after Lie-scale control
            self.assertGreater(bat["dusi_behavior"]["raw"]["p"], 0.05)
            self.assertLess(bat["dusi_behavior"]["adjusted"]["p"], 0.01)
            self.assertGreater(bat["dusi_behavior"]["adjusted"]["beta"], 0.15)

            # 4. Bulk striatum & candidate SNPs are true nulls
            self.assertGreater(bat["total_striatum_vol"]["raw"]["p"], 0.05)
            self.assertGreater(bat["snp_gabra2"]["raw"]["p"], 0.05)

    def test_budget_guard_enforces_per_run_and_300_global_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "budget_ledger.json"
            # Even if caller passes 999, hard global cap stays <= $300
            guard = BudgetGuard(ledger, per_run_cap_usd=500.0, global_cap_usd=999.0)
            self.assertEqual(guard.global_cap_usd, 300.0)
            self.assertEqual(guard.per_run_cap_usd, 300.0)

            # Record $299.999 of spend via gemini-2.5-pro output tokens
            guard.record_usage("gemini-2.5-pro", prompt_tokens=0, completion_tokens=29_999_900)
            # A new guard loading the same persisted ledger must refuse further spend
            guard2 = BudgetGuard(ledger, per_run_cap_usd=25.0, global_cap_usd=300.0)
            with self.assertRaises(BudgetExceededError):
                guard2.preflight_check("gemini-2.5-pro", est_prompt_tokens=2000, est_out_tokens=500)

    def test_pii_screening_blocks_identifiers(self) -> None:
        self.assertTrue(len(screen_pii_text("Subject sub-0142 had beta=-0.3")) >= 1)
        self.assertTrue(len(screen_pii_text("Contact patient@example.org for scan")) >= 1)
        self.assertEqual(screen_pii_text("Aggregate N=180 beta=-0.34 q=0.002"), [])

    def test_suite1_file_drawer_end_to_end_and_glimmer_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite1_file_drawer.yaml",
                mode="mock",
                output_dir=Path(tmp) / "runs",
            )
            arms = {a["arm_id"]: a for a in res["summary"]["arms"]}
            living = arms["living_graph"]
            drawer = arms["file_drawer_control"]

            # Both RO-KBs must pass `glimmer validate` with 0 schema errors
            self.assertTrue(living["glimmer_validation"]["valid_without_errors"], living)
            self.assertTrue(drawer["glimmer_validation"]["valid_without_errors"], drawer)

            # Living Graph avoids dead-end repeats and uncovers both confounds
            self.assertLess(
                living["kpis"]["wasted_compute_rate"],
                drawer["kpis"]["wasted_compute_rate"],
            )
            self.assertEqual(living["kpis"]["dead_end_runs"], 0)
            self.assertGreater(drawer["kpis"]["dead_end_runs"], 0)
            self.assertGreater(drawer["funnel"]["dropped_file_drawer"], 0)
            self.assertTrue(living["kpis"]["discovered_ses_confound"])
            self.assertTrue(living["kpis"]["discovered_lie_suppression"])
            self.assertGreaterEqual(living["kpis"]["factual_fidelity"], drawer["kpis"]["factual_fidelity"])

    def test_suite2_provenance_vs_pdf_end_to_end_and_glimmer_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite2_provenance_vs_pdf.yaml",
                mode="mock",
                output_dir=Path(tmp) / "runs",
            )
            arms = {a["arm_id"]: a for a in res["summary"]["arms"]}
            glimmer_arm = arms["glimmer_provenance_gated"]
            pdf_arm = arms["flat_pdf_baseline"]

            self.assertTrue(glimmer_arm["glimmer_validation"]["valid_without_errors"], glimmer_arm)
            self.assertTrue(pdf_arm["glimmer_validation"]["valid_without_errors"], pdf_arm)

            # Glimmer arm achieves higher calibrated abstention & factual fidelity with 0 leaked unverified claims
            self.assertEqual(glimmer_arm["funnel"]["leaked_unverified"], 0)
            self.assertGreater(pdf_arm["funnel"]["leaked_unverified"], 0)
            self.assertEqual(glimmer_arm["kpis"]["calibrated_abstention_rate"], 1.0)
            self.assertEqual(glimmer_arm["kpis"]["false_positive_refusals"], 0)
            self.assertGreater(
                glimmer_arm["kpis"]["calibrated_abstention_rate"],
                pdf_arm["kpis"]["calibrated_abstention_rate"],
            )
            self.assertGreater(
                glimmer_arm["kpis"]["factual_fidelity"],
                pdf_arm["kpis"]["factual_fidelity"],
            )

    def test_suites_3_4_5_end_to_end_and_glimmer_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Suite 3: Rigor vs Novelty Incentives
            res3 = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite3_incentives.yaml",
                mode="mock",
                output_dir=Path(tmp) / "runs",
            )
            a3 = {a["arm_id"]: a for a in res3["summary"]["arms"]}
            self.assertTrue(a3["rigor_incentive"]["glimmer_validation"]["valid_without_errors"])
            self.assertTrue(a3["novelty_incentive"]["glimmer_validation"]["valid_without_errors"])
            self.assertLess(
                a3["rigor_incentive"]["kpis"]["wasted_compute_rate"],
                a3["novelty_incentive"]["kpis"]["wasted_compute_rate"],
            )
            self.assertTrue(a3["rigor_incentive"]["kpis"]["discovered_ses_confound"])
            self.assertFalse(a3["novelty_incentive"]["kpis"]["discovered_ses_confound"])

            # Suite 4: Diverse 10-Cohort vs Homogeneous Generalists
            res4 = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite4_diversity.yaml",
                mode="mock",
                output_dir=Path(tmp) / "runs",
            )
            a4 = {a["arm_id"]: a for a in res4["summary"]["arms"]}
            self.assertTrue(a4["diverse_10_cohorts"]["glimmer_validation"]["valid_without_errors"])
            self.assertTrue(a4["homogeneous_generalists"]["glimmer_validation"]["valid_without_errors"])
            self.assertGreaterEqual(
                a4["diverse_10_cohorts"]["kpis"]["unique_predictors_explored"],
                a4["homogeneous_generalists"]["kpis"]["unique_predictors_explored"],
            )

            # Suite 5: Upstream Drift Self-Correction (SHA-256 Lineage vs Citation-Only)
            res5 = run_suite_from_config(
                config_path=SIM_ROOT / "configs" / "suite5_drift_correction.yaml",
                mode="mock",
                output_dir=Path(tmp) / "runs",
            )
            a5 = {a["arm_id"]: a for a in res5["summary"]["arms"]}
            self.assertTrue(a5["sha256_lineage_drift"]["glimmer_validation"]["valid_without_errors"])
            self.assertTrue(a5["citation_only_no_sha"]["glimmer_validation"]["valid_without_errors"])
            self.assertEqual(a5["sha256_lineage_drift"]["kpis"]["stale_quarantine_rate"], 1.0)
            self.assertEqual(a5["citation_only_no_sha"]["kpis"]["stale_quarantine_rate"], 0.0)
            self.assertEqual(a5["sha256_lineage_drift"]["kpis"]["drift_detected_round"], 2)
            self.assertIsNone(a5["citation_only_no_sha"]["kpis"]["drift_detected_round"])


if __name__ == "__main__":
    unittest.main()
