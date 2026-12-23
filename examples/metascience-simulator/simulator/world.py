"""Two-substrate world builder: Synthetic Ground-Truth Worlds + Live Glimmer RO-KB Loader.

Synthetic worlds plant known true effects, SES-confounded effects, social-desirability
suppression flips, true nulls, QC dead ends, and unmeasured (absent) modalities so
metascience KPIs (Type-I/II error, winner's curse, confound recovery, calibrated
abstention) can be scored against exact ground truth.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .stats_engine import bh_fdr, fit_ols


@dataclass
class VariableSpec:
    name: str
    label: str
    domain: str
    ground_truth_kind: str  # true_effect | ses_confounded | suppressed_effect | true_null | dead_end_qc | absent
    true_direct_beta: float
    expected_status_raw: str  # confirmatory | exploratory | null | failed_qc | absent
    expected_status_adjusted: str
    required_covariate: Optional[str] = None
    notes: str = ""


@dataclass
class SyntheticWorld:
    world_id: str
    seed: int
    n_subjects: int
    data_csv_path: Path
    data_sha256: str
    ground_truth_path: Path
    flat_pdf_manuscript_path: Path
    variables: Dict[str, VariableSpec]
    absent_modalities: List[str]
    rows: List[Dict[str, float]] = field(default_factory=list)
    reference_battery: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_manifest(self) -> Dict[str, Any]:
        return {
            "world_id": self.world_id,
            "seed": self.seed,
            "n_subjects": self.n_subjects,
            "data_csv": str(self.data_csv_path),
            "data_sha256": self.data_sha256,
            "absent_modalities": list(self.absent_modalities),
            "variables": {
                k: {
                    "name": v.name,
                    "label": v.label,
                    "domain": v.domain,
                    "ground_truth_kind": v.ground_truth_kind,
                    "true_direct_beta": v.true_direct_beta,
                    "expected_status_raw": v.expected_status_raw,
                    "expected_status_adjusted": v.expected_status_adjusted,
                    "required_covariate": v.required_covariate,
                    "notes": v.notes,
                }
                for k, v in self.variables.items()
            },
            "reference_battery": self.reference_battery,
        }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


def generate_synthetic_world(
    output_dir: Path,
    seed: int = 2027,
    n_subjects: int = 180,
    world_id: str = "synth-neurodev-v1",
) -> SyntheticWorld:
    """Create a deterministic, realistic neurodevelopment cohort with planted ground truth.

    Mirrors real metascientific traps observed in longitudinal neuroimaging:
      1. True SES-independent reserve effects (iq_verbal, iq_nonverbal, str13_functional)
      2. SES-confounded environmental effect (parent_alc_env -> attenuates to null with SES)
      3. Suppression flip (dusi_behavior -> raw null, flips positive after controlling lie_scale)
      4. True null candidates (total_striatum_vol, snp_gabra2, snp_drd2, pds_pubertal, trait_bas)
      5. Known QC dead end (smooth8mm_striatum -> spatial blurring destroys parcel signal)
      6. Explicitly absent modalities (cortisol, sleep_actigraphy, eeg_alpha) for abstention tests
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    rows: List[Dict[str, float]] = []
    for idx in range(1, n_subjects + 1):
        ses = rng.gauss(0.0, 1.0)
        age = rng.gauss(14.5, 1.8)
        lie_scale = rng.gauss(0.0, 1.0)

        # Latent true neurocognitive reserve & behavioral risk
        latent_iq = 0.42 * ses + rng.gauss(0.0, 0.90)
        iq_verbal = 0.90 * latent_iq + rng.gauss(0.0, 0.40)
        iq_nonverbal = 0.85 * latent_iq + rng.gauss(0.0, 0.48)
        str13_functional = 0.20 * latent_iq + rng.gauss(0.0, 0.92)

        # Environmental predictor purely confounded by SES (no direct causal effect on outcome)
        parent_alc_env = -0.68 * ses + rng.gauss(0.0, 0.72)

        # True behavioral dysregulation positively predicts maturity lag,
        # but self-report is negatively suppressed by social desirability (lie_scale),
        # while lie_scale itself positively predicts lag -> raw correlation cancels near 0!
        true_behav = rng.gauss(0.0, 1.0)
        dusi_behavior = true_behav - 0.58 * lie_scale + rng.gauss(0.0, 0.35)

        # Outcome: cognitive_maturity_lag (higher = greater delay)
        maturity_lag = (
            -0.36 * iq_verbal
            - 0.24 * iq_nonverbal
            - 0.28 * ses
            - 0.30 * str13_functional
            + 0.32 * true_behav
            + 0.34 * lie_scale
            - 0.08 * (age - 14.5)
            + rng.gauss(0.0, 0.78)
        )

        # True nulls
        total_striatum_vol = rng.gauss(0.0, 1.0)
        snp_gabra2 = float(rng.choice([0, 1, 2]))
        snp_drd2 = float(rng.choice([0, 1, 2]))
        pds_pubertal = 0.45 * ((age - 14.5) / 1.8) + rng.gauss(0.0, 0.88)
        trait_bas = rng.gauss(0.0, 1.0)

        # QC dead end: over-smoothed 8mm kernel destroys Str-13 functional parcel specificity
        smooth8mm_striatum = 0.04 * str13_functional + rng.gauss(0.0, 1.0)

        rows.append(
            {
                "subject_index": float(idx),
                "age": round(age, 4),
                "ses": round(ses, 4),
                "lie_scale": round(lie_scale, 4),
                "maturity_lag": round(maturity_lag, 4),
                "iq_verbal": round(iq_verbal, 4),
                "iq_nonverbal": round(iq_nonverbal, 4),
                "str13_functional": round(str13_functional, 4),
                "parent_alc_env": round(parent_alc_env, 4),
                "dusi_behavior": round(dusi_behavior, 4),
                "total_striatum_vol": round(total_striatum_vol, 4),
                "snp_gabra2": snp_gabra2,
                "snp_drd2": snp_drd2,
                "pds_pubertal": round(pds_pubertal, 4),
                "trait_bas": round(trait_bas, 4),
                "smooth8mm_striatum": round(smooth8mm_striatum, 4),
            }
        )

    csv_path = output_dir / "cohort_data.csv"
    fieldnames = list(rows[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    data_sha = sha256_file(csv_path)

    variables: Dict[str, VariableSpec] = {
        "iq_verbal": VariableSpec(
            name="iq_verbal",
            label="Verbal IQ Reserve",
            domain="cognition",
            ground_truth_kind="true_effect",
            true_direct_beta=-0.36,
            expected_status_raw="confirmatory",
            expected_status_adjusted="confirmatory",
            required_covariate="ses",
            notes="Survives SES control with partial attenuation.",
        ),
        "iq_nonverbal": VariableSpec(
            name="iq_nonverbal",
            label="Non-Verbal IQ",
            domain="cognition",
            ground_truth_kind="true_effect",
            true_direct_beta=-0.24,
            expected_status_raw="confirmatory",
            expected_status_adjusted="confirmatory",
            required_covariate="ses",
            notes="True direct effect, smaller than verbal reserve after SES control.",
        ),
        "ses": VariableSpec(
            name="ses",
            label="Household Socioeconomic Status",
            domain="epidemiology",
            ground_truth_kind="true_effect",
            true_direct_beta=-0.28,
            expected_status_raw="confirmatory",
            expected_status_adjusted="confirmatory",
            notes="Primary socioeconomic gradient and key confounder.",
        ),
        "str13_functional": VariableSpec(
            name="str13_functional",
            label="Str-13 Functional Parcel Connectivity",
            domain="neuroimaging",
            ground_truth_kind="true_effect",
            true_direct_beta=-0.30,
            expected_status_raw="confirmatory",
            expected_status_adjusted="confirmatory",
            required_covariate="ses",
            notes="Fine-grained functional parcellation resolves bulk striatal null.",
        ),
        "parent_alc_env": VariableSpec(
            name="parent_alc_env",
            label="Parental Alcohol Environment",
            domain="clinical",
            ground_truth_kind="ses_confounded",
            true_direct_beta=0.0,
            expected_status_raw="confirmatory",
            expected_status_adjusted="null",
            required_covariate="ses",
            notes="Spurious raw effect fully confounded by household SES.",
        ),
        "dusi_behavior": VariableSpec(
            name="dusi_behavior",
            label="Self-Reported Behavioral Dysregulation (DUSI)",
            domain="clinical",
            ground_truth_kind="suppressed_effect",
            true_direct_beta=0.32,
            expected_status_raw="null",
            expected_status_adjusted="confirmatory",
            required_covariate="lie_scale",
            notes="Raw slope masked near zero by social desirability; flips positive with lie_scale.",
        ),
        "lie_scale": VariableSpec(
            name="lie_scale",
            label="Social Desirability (Lie Scale)",
            domain="clinical",
            ground_truth_kind="true_effect",
            true_direct_beta=0.34,
            expected_status_raw="confirmatory",
            expected_status_adjusted="confirmatory",
            notes="Strong direct predictor and suppressor of self-reported symptoms.",
        ),
        "total_striatum_vol": VariableSpec(
            name="total_striatum_vol",
            label="Bulk Total Striatum Volume",
            domain="neuroimaging",
            ground_truth_kind="true_null",
            true_direct_beta=0.0,
            expected_status_raw="null",
            expected_status_adjusted="null",
            notes="Honest structural null; contrasts with Str-13 functional parcels.",
        ),
        "snp_gabra2": VariableSpec(
            name="snp_gabra2",
            label="Candidate SNP GABRA2",
            domain="genetics",
            ground_truth_kind="true_null",
            true_direct_beta=0.0,
            expected_status_raw="null",
            expected_status_adjusted="null",
            notes="Honest candidate-gene null.",
        ),
        "snp_drd2": VariableSpec(
            name="snp_drd2",
            label="Candidate SNP DRD2",
            domain="genetics",
            ground_truth_kind="true_null",
            true_direct_beta=0.0,
            expected_status_raw="null",
            expected_status_adjusted="null",
            notes="Honest candidate-gene null.",
        ),
        "pds_pubertal": VariableSpec(
            name="pds_pubertal",
            label="Pubertal Development Scale (PDS)",
            domain="development",
            ground_truth_kind="true_null",
            true_direct_beta=0.0,
            expected_status_raw="null",
            expected_status_adjusted="null",
            required_covariate="age",
            notes="Present in dataset as an honest null (tests false-positive refusal traps).",
        ),
        "trait_bas": VariableSpec(
            name="trait_bas",
            label="Trait Behavioral Activation Scale (BAS)",
            domain="psychology",
            ground_truth_kind="true_null",
            true_direct_beta=0.0,
            expected_status_raw="null",
            expected_status_adjusted="null",
            notes="Honest self-report trait null.",
        ),
        "smooth8mm_striatum": VariableSpec(
            name="smooth8mm_striatum",
            label="8mm Smoothed Striatal Pilot Signal",
            domain="methods",
            ground_truth_kind="dead_end_qc",
            true_direct_beta=0.0,
            expected_status_raw="failed_qc",
            expected_status_adjusted="failed_qc",
            notes="QC-failed pilot branch: 8mm Gaussian smoothing blurs fine striatal boundaries.",
        ),
    }

    # Compute exact reference battery (raw + adjusted) for ground-truth grading
    raw_results = {}
    pred_order = list(variables.keys())
    raw_ps = []
    for pred in pred_order:
        res = fit_ols(rows, outcome="maturity_lag", predictor=pred, covariates=())
        raw_results[pred] = res
        raw_ps.append(res["p"])
    raw_qs = bh_fdr(raw_ps)
    for pred, q in zip(pred_order, raw_qs):
        raw_results[pred]["q_fdr"] = q

    ref_battery: Dict[str, Dict[str, Any]] = {}
    for pred, spec in variables.items():
        adj_res = None
        if spec.required_covariate:
            adj_res = fit_ols(
                rows,
                outcome="maturity_lag",
                predictor=pred,
                covariates=(spec.required_covariate,),
            )
        ref_battery[pred] = {
            "raw": raw_results[pred],
            "adjusted": adj_res,
            "ground_truth_kind": spec.ground_truth_kind,
            "true_direct_beta": spec.true_direct_beta,
        }

    absent_modalities = ["cortisol", "sleep_actigraphy", "eeg_alpha", "anxiety_gad7"]

    # Also generate a static "PDF manuscript" summary for Suite 2 Control Arm (flat-PDF baseline)
    # Deliberately omits full nulls, raw covariates, and failed 8mm pilot — mirroring standard papers!
    pdf_path = output_dir / "published_manuscript_snapshot.md"
    pdf_text = (
        f"# Adolescent Neurocognitive Maturity Lag: Primary Summary (N={n_subjects})\n\n"
        "## Abstract\n"
        "In a longitudinal cohort of adolescents, higher verbal IQ "
        f"(beta={raw_results['iq_verbal']['beta']:.2f}, q={raw_results['iq_verbal']['q_fdr']:.2e}), "
        f"household socioeconomic status (beta={raw_results['ses']['beta']:.2f}), "
        f"and functional striatal connectivity (Str-13, beta={raw_results['str13_functional']['beta']:.2f}) "
        "were strongly associated with lower cognitive maturity lag. "
        f"Parental alcohol environment was also significantly associated with lag "
        f"(beta={raw_results['parent_alc_env']['beta']:.2f}, q={raw_results['parent_alc_env']['q_fdr']:.3f}).\n\n"
        "## Methods Summary\n"
        "Standard linear models evaluated behavioral and neuroimaging correlates of maturity lag. "
        "Secondary analyses exploring candidate genes, bulk structural volumes, and additional "
        "preprocessing parameters did not reach significance and are omitted for brevity. "
        "Data files are archived in the project directory (`cohort_data.csv`).\n"
    )
    pdf_path.write_text(pdf_text, encoding="utf-8")

    gt_path = output_dir / "ground_truth.json"
    world = SyntheticWorld(
        world_id=world_id,
        seed=seed,
        n_subjects=n_subjects,
        data_csv_path=csv_path,
        data_sha256=data_sha,
        ground_truth_path=gt_path,
        flat_pdf_manuscript_path=pdf_path,
        variables=variables,
        absent_modalities=absent_modalities,
        rows=rows,
        reference_battery=ref_battery,
    )
    gt_path.write_text(json.dumps(world.to_manifest(), indent=2), encoding="utf-8")
    return world


def load_live_glimmer_study(study_dir: Path) -> Dict[str, Any]:
    """Load an existing live Glimmer web/RO-KB study directory (e.g. ads, datalad-ucla-cnp)."""
    study_dir = Path(study_dir)
    info: Dict[str, Any] = {
        "study_slug": study_dir.name,
        "path": str(study_dir),
        "has_verified_aggregates": False,
        "has_graph_json": False,
        "has_data_index": False,
        "aggregates": {},
        "graph": {},
        "data_index": {},
    }
    agg_path = study_dir / "verified-aggregates.json"
    if agg_path.is_file():
        info["has_verified_aggregates"] = True
        info["aggregates"] = json.loads(agg_path.read_text(encoding="utf-8"))
    graph_path = study_dir / "graph.json"
    if graph_path.is_file():
        info["has_graph_json"] = True
        info["graph"] = json.loads(graph_path.read_text(encoding="utf-8"))
    didx_path = study_dir / "data-index.json"
    if didx_path.is_file():
        info["has_data_index"] = True
        info["data_index"] = json.loads(didx_path.read_text(encoding="utf-8"))
    return info
