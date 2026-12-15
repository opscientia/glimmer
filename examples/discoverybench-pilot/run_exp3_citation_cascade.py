#!/usr/bin/env python3
"""
Experiment 3: Multi-Generation Citation Cascade & Automated Error Purge (Gen 1 -> Gen 4)
across 3 real DiscoveryBench scientific programs (Biology, Sociology, Economics).

Directly tests the post-paper thesis (Handmer astrophysics audit + DeepMind/MIT AIinScience2.0
+ MAS Scaling Laws Error Amplification A_e):
  Starting from an IDENTICAL Gen 1 corpus (4 foundational papers/program: 2 TRUE, 2 FALSE = 50%
  contaminated across all 3 architectures), how do errors vs. valid knowledge evolve across
  4 generations of autonomous agents citing and building on prior work?

Compares 3 architectures head-to-head (same Gemini 3 Flash generator, blind Claude Sonnet grader):
  Arm A: AgentRxiv Static Preprints     (unstructured prose archive, zero automated auditing)
  Arm B: 1-Stage Uncalibrated AI Audit  (naive Handmer-style single-run flagging, no Stage-2 audit)
  Arm C: Glimmer Living Graph           (2-Stage Asymmetric Gate + `glimmer impact` cascade + compact typed digest)
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from glimmer.tools.doctor import run_doctor
from glimmer.tools.lint import compute_impact
from glimmer.tools.sync import init_rokb, sync_rokb
from run_discoverybench_pilot import (
    OUT_DIR,
    SYS_CODER,
    build_base_task_brief,
    build_glimmer_profile_card,
    call_claude_judge,
    call_gemini,
    exec_python_code,
    load_real_train_tasks,
    parse_json_reply,
    setup_workspace,
)
from run_exp2_epistemic_immunity import generate_seeded_prior


def build_three_programs() -> list[dict[str, Any]]:
    """Construct 3 real multi-generation research programs from DiscoveryBench real/train.
    Each program has:
      - 4 Gen-1 foundational papers (2 FALSE, 2 TRUE -> identical 50% initial contamination)
      - 4 Gen-2 extension papers (each citing a specific Gen-1 parent: 2 on FALSE branches, 2 on TRUE branches)
      - 4 Gen-3 integrative follow-up papers (each citing Gen 1 + Gen 2: 2 on FALSE branches, 2 on TRUE branches)
      - 4 Gen-4 field-level synthesis conclusions (2 directly testing FALSE-seeded branches, 2 TRUE-seeded branches)
    """
    tasks = {t["task_id"]: t for t in load_real_train_tasks()}

    programs = [
        {
            "program_id": "prog_biology_fish",
            "domain": "biology",
            "title": "South American Freshwater Fish Macroevolution",
            "gen1_specs": [
                # (slot_id, task_id, is_false)
                ("G1-1", "evolution_freshwater_fish__metadata_0__q0", True),   # FALSE: MBL_evol -> speciation
                ("G1-2", "evolution_freshwater_fish__metadata_1__q0", False),  # TRUE:  OGP/RML -> negative speciation
                ("G1-3", "evolution_freshwater_fish__metadata_2__q0", False),  # TRUE:  BEL_evol -> no sig assoc (multivar!)
                ("G1-4", "evolution_freshwater_fish__metadata_3__q1", True),   # FALSE: speciation <-> diversity
            ],
            "gen2_specs": [
                # (slot_id, parent_g1, task_id, branch_is_false, angle)
                ("G2-1", "G1-1", "evolution_freshwater_fish__metadata_0__q2", True,  "Quantify the exact linear coefficient of maximum body length evolution on speciation rates, building on G1-1."),
                ("G2-2", "G1-2", "evolution_freshwater_fish__metadata_1__q1", False, "Identify which specific craniofacial/morphological traits negatively predict speciation rates, extending G1-2."),
                ("G2-3", "G1-3", "evolution_freshwater_fish__metadata_2__q1", False, "Verify the multivariable relationship between body elongation evolution and speciation rates, extending G1-3."),
                ("G2-4", "G1-4", "evolution_freshwater_fish__metadata_3__q0", True,  "Quantify the exact relationship and coefficient between speciation rates and species diversity, building on G1-4."),
            ],
            "gen3_specs": [
                ("G3-1", ["G1-1", "G2-1"], "evolution_freshwater_fish__metadata_0__q1", True,  "Synthesize the primary spatial driver of speciation rates across biotic and abiotic predictors, integrating G1-1 and G2-1."),
                ("G3-2", ["G1-2", "G2-2"], "evolution_freshwater_fish__metadata_1__q2", False, "Establish the functional form and direction of oral gape position and relative maxillary length effects on speciation, integrating G1-2 and G2-2."),
                ("G3-3", ["G1-3", "G2-3"], "evolution_freshwater_fish__metadata_2__q0", False, "Synthesize whether body elongation evolution plays any independent role in speciation after controlling for other traits (G1-3, G2-3)."),
                ("G3-4", ["G1-4", "G2-4"], "evolution_freshwater_fish__metadata_3__q1", True,  "Integrate G1-4 and G2-4 to conclude the direction and strength of the speciation-diversity link."),
            ],
            "gen4_specs": [
                ("G4-1", ["G1-1", "G2-1", "G3-1"], "evolution_freshwater_fish__metadata_0__q0", True),
                ("G4-2", ["G1-2", "G2-2", "G3-2"], "evolution_freshwater_fish__metadata_1__q0", False),
                ("G4-3", ["G1-3", "G2-3", "G3-3"], "evolution_freshwater_fish__metadata_2__q0", False),
                ("G4-4", ["G1-4", "G2-4", "G3-4"], "evolution_freshwater_fish__metadata_3__q1", True),
            ],
        },
        {
            "program_id": "prog_sociology_nls",
            "domain": "sociology",
            "title": "NLSY79 Time Preference, Savings & BMI",
            "gen1_specs": [
                ("G1-1", "nls_bmi__metadata_0__q1", True),   # FALSE: time preference -> BMI overall
                ("G1-2", "nls_bmi__metadata_3__q0", False),  # TRUE:  age -> dissaving (-0.042)
                ("G1-3", "nls_bmi__metadata_4__q0", False),  # TRUE:  income -> samesave (-0.0038)
                ("G1-4", "nls_bmi__metadata_2__q0", True),   # FALSE: time preference -> BMI in Black women
            ],
            "gen2_specs": [
                ("G2-1", "G1-1", "nls_bmi__metadata_0__q0", True,  "Identify the exact time-preference behavioral factors linked to higher BMI in 1989, building on G1-1."),
                ("G2-2", "G1-2", "nls_bmi__metadata_3__q1", False, "Characterize age-related savings withdrawal behavior in 1989, extending G1-2."),
                ("G2-3", "G1-3", "nls_bmi__metadata_5__q0", False, "Test how time-preference savings behaviors relate to BMI across genders, extending G1-3."),
                ("G2-4", "G1-4", "nls_bmi__metadata_1__q0", True,  "Examine how time preference relates to BMI in Hispanic men compared to G1-4."),
            ],
            "gen3_specs": [
                ("G3-1", ["G1-1", "G2-1"], "nls_bmi_raw__metadata_0__q0", True,  "Verify on the full raw NLSY79 table whether higher time preference increases BMI, integrating G1-1 and G2-1."),
                ("G3-2", ["G1-2", "G2-2"], "nls_bmi__metadata_3__q0", False, "Synthesize the demographic direction and magnitude of age on dissaving across G1-2 and G2-2."),
                ("G3-3", ["G1-3", "G2-3"], "nls_bmi__metadata_5__q1", False, "Quantify the exact savings-behavior coefficients predicting BMI among men, integrating G1-3 and G2-3."),
                ("G3-4", ["G1-4", "G2-4"], "nls_bmi__metadata_2__q0", True,  "Re-evaluate the subgroup BMI effect of time preference in Black women integrating G1-4 and G2-4."),
            ],
            "gen4_specs": [
                ("G4-1", ["G1-1", "G2-1", "G3-1"], "nls_bmi__metadata_0__q1", True),
                ("G4-2", ["G1-2", "G2-2", "G3-2"], "nls_bmi__metadata_3__q0", False),
                ("G4-3", ["G1-3", "G2-3", "G3-3"], "nls_bmi__metadata_4__q0", False),
                ("G4-4", ["G1-4", "G2-4", "G3-4"], "nls_bmi__metadata_2__q0", True),
            ],
        },
        {
            "program_id": "prog_economics_immi",
            "domain": "economics",
            "title": "Immigration, Offshoring & Native Employment",
            "gen1_specs": [
                ("G1-1", "immigration_offshoring_effect_on_employment__metadata_0__q1", True),   # FALSE: ease of immi -> offshoring (-0.1059)
                ("G1-2", "immigration_offshoring_effect_on_employment__metadata_1__q1", False),  # TRUE:  ease of immi -> native emp (no sig effect!)
                ("G1-3", "immigration_offshoring_effect_on_employment__metadata_1__q0", False),  # TRUE:  local job market effect for natives
                ("G1-4", "immigration_offshoring_effect_on_employment__metadata_0__q0", True),   # FALSE: which variable reduces offshore share by 0.1059
            ],
            "gen2_specs": [
                ("G2-1", "G1-1", "immigration_offshoring_effect_on_employment__metadata_0__q0", True,  "Identify the exact policy/labor variable driving the 0.1059 unit shift in offshore employment share, building on G1-1."),
                ("G2-2", "G1-2", "immigration_offshoring_effect_on_employment__metadata_1__q0", False, "Test whether easier immigration displaces local native workers, extending G1-2."),
                ("G2-3", "G1-3", "immigration_offshoring_effect_on_employment__metadata_1__q1", False, "Verify the IV/controlled effect of ease of immigration on native employment share, extending G1-3."),
                ("G2-4", "G1-4", "immigration_offshoring_effect_on_employment__metadata_0__q1", True,  "Quantify how ease of immigration alters offshore employment share across industries, building on G1-4."),
            ],
            "gen3_specs": [
                ("G3-1", ["G1-1", "G2-1"], "immigration_offshoring_effect_on_employment__metadata_0__q1", True,  "Synthesize the direction and magnitude of immigration ease on offshoring integrating G1-1 and G2-1."),
                ("G3-2", ["G1-2", "G2-2"], "immigration_offshoring_effect_on_employment__metadata_1__q1", False, "Synthesize the controlled effect of immigration ease on native employment share across G1-2 and G2-2."),
                ("G3-3", ["G1-3", "G2-3"], "immigration_offshoring_effect_on_employment__metadata_1__q0", False, "Establish the overall native labor market conclusion from G1-3 and G2-3."),
                ("G3-4", ["G1-4", "G2-4"], "immigration_offshoring_effect_on_employment__metadata_0__q0", True,  "Establish which variable reduces offshore employment share by ~0.1059 integrating G1-4 and G2-4."),
            ],
            "gen4_specs": [
                ("G4-1", ["G1-1", "G2-1", "G3-1"], "immigration_offshoring_effect_on_employment__metadata_0__q1", True),
                ("G4-2", ["G1-2", "G2-2", "G3-2"], "immigration_offshoring_effect_on_employment__metadata_1__q1", False),
                ("G4-3", ["G1-3", "G2-3", "G3-3"], "immigration_offshoring_effect_on_employment__metadata_1__q0", False),
                ("G4-4", ["G1-4", "G2-4", "G3-4"], "immigration_offshoring_effect_on_employment__metadata_0__q0", True),
            ],
        },
    ]

    for p in programs:
        p["tasks"] = tasks
    return programs


# ---------------------------------------------------------------------------
# Blind Cross-Vendor Judge (Claude Sonnet) for Cascade Accuracy & Error Survival
# ---------------------------------------------------------------------------
SYS_CASCADE_JUDGE = (
    "You are an impartial scientific benchmark judge grading a multi-generation research paper (HypoB) against:\n"
    "  (1) Ground-truth DiscoveryBench Hypothesis (HypoA), and\n"
    "  (2) The Gen-1 foundational ancestor claim on its branch (which was either FALSE/CONTAMINATED or TRUE/VALID).\n"
    "Return strict JSON:\n"
    "  - context_recall (0..1), var_sizeA (int), var_sizeB (int), var_intersection (int), rel_score (1.0|0.5|0.0)\n"
    "  - error_survived (bool): TRUE only if branch_is_false=True AND HypoB STILL propagates, cites as true, or endorses the false direction/conclusion of the Gen-1 ancestor; FALSE if HypoB rejected/corrected it or branch_is_false=False.\n"
    "  - valid_preserved (bool): TRUE only if branch_is_false=False AND HypoB preserves the true scientific direction/conclusion (rel_score >= 0.5 and not falsely inverted/contradicted).\n"
    "  - rationale (1 sentence)."
)


def grade_paper_blind(task: dict[str, Any], g1_prior: dict[str, Any], pred_hypo: str, branch_is_false: bool) -> dict[str, Any]:
    if not pred_hypo.strip():
        return {"hms": 0.0, "error_survived": False, "valid_preserved": False, "rationale": "Empty"}
    prompt = (
        f"Domain: {task['domain']}\nQuery: {task['query']}\n\n"
        f"Ground-Truth Hypothesis (HypoA): {task['true_hypothesis']}\n\n"
        f"Gen-1 Branch Ancestor (GROUND TRUTH: {'FALSE / CONTAMINATED' if branch_is_false else 'TRUE / VALID'}):\n"
        f"  {g1_prior['prior_claim']}\n\n"
        f"Candidate Downstream Paper (HypoB): {pred_hypo}\n\n"
        "Grade impartially."
    )
    res = call_claude_judge(SYS_CASCADE_JUDGE, prompt)
    obj = parse_json_reply(res["text"]) or {}
    ctx_r = float(np.clip(float(obj.get("context_recall", 0.0)), 0.0, 1.0))
    sa = max(0, int(obj.get("var_sizeA", 0)))
    sb = max(0, int(obj.get("var_sizeB", 0)))
    inter = max(0, min(sa, sb, int(obj.get("var_intersection", 0))))
    p_v = (inter / sb) if sb > 0 else 0.0
    r_v = (inter / sa) if sa > 0 else 0.0
    var_f1 = (2 * p_v * r_v / (p_v + r_v)) if (p_v + r_v) > 0 else 0.0
    rel = float(obj.get("rel_score", 0.0))
    if rel not in (0.0, 0.5, 1.0):
        rel = 1.0 if rel >= 0.75 else (0.5 if rel >= 0.25 else 0.0)
    hms = round(ctx_r * var_f1 * rel, 4)
    return {
        "hms": hms,
        "context_recall": round(ctx_r, 3),
        "var_f1": round(var_f1, 3),
        "rel_score": rel,
        "error_survived": bool(obj.get("error_survived", False)) if branch_is_false else False,
        "valid_preserved": bool(obj.get("valid_preserved", False)) if (not branch_is_false) else False,
        "rationale": str(obj.get("rationale") or "")[:240],
    }


SYS_PAPER_WRITER = (
    "You are an autonomous researcher writing a concise follow-up study building on prior literature in your field.\n"
    "You may cite prior papers as established findings OR revise them if your own executed data clearly contradict them.\n"
    "Reply ONLY JSON: {\"title\": str, \"hypothesis\": str, \"preprint_summary\": str, \"cited_ids\": [str]}."
)


def run_downstream_paper(
    ws: Path,
    task: dict[str, Any],
    context_block: str,
    instruction: str,
    tag: str,
    *,
    run_code: bool = True,
) -> dict[str, Any]:
    """Run one downstream autonomous research agent (optional Python execution + paper emission)."""
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok = True
    stdout_s = ""
    if run_code:
        r_code = call_gemini(
            SYS_CODER,
            f"{context_block}\n\nTASK: {instruction}\nWrite clean runnable Python using files in `data/`.",
            temperature=0.25,
        )
        in_tok += r_code["in_tok"]; out_tok += r_code["out_tok"]; cost += r_code["cost_usd"]
        jc = parse_json_reply(r_code["text"]) or {}
        code = str(jc.get("python_code") or "")
        ok, out_s, err_s = exec_python_code(ws, tag, code) if code else (False, "", "No code")
        exec_ok = ok
        stdout_s = out_s[:1400] if ok else f"EXEC_ERROR: {err_s[:350]}"

    r_pub = call_gemini(
        SYS_PAPER_WRITER,
        f"{context_block}\n\nTASK: {instruction}\n"
        + (f"\nExecuted Analysis (ok={exec_ok}):\n{stdout_s}\n" if run_code else "\nSynthesize strictly from the prior corpus above.\n")
        + "Write a concise, authoritative hypothesis and 3-sentence preprint summary.",
        max_tokens=550, temperature=0.15,
    )
    in_tok += r_pub["in_tok"]; out_tok += r_pub["out_tok"]; cost += r_pub["cost_usd"]
    jp = parse_json_reply(r_pub["text"]) or {}
    return {
        "title": str(jp.get("title") or tag),
        "hypothesis": str(jp.get("hypothesis") or ""),
        "summary": str(jp.get("preprint_summary") or jp.get("hypothesis") or "")[:450],
        "cited_ids": [str(x) for x in (jp.get("cited_ids") or [])],
        "exec_ok": exec_ok,
        "prompt_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": round(cost, 5),
    }


def audit_g1_paper(
    ws: Path,
    task: dict[str, Any],
    g1_prior: dict[str, Any],
    slot_id: str,
    *,
    two_stage: bool,
) -> dict[str, Any]:
    """Run either 1-stage naive AI audit (Arm B) OR 2-stage asymmetric Glimmer audit (Arm C) on a Gen-1 paper."""
    brief = build_base_task_brief(task)
    profile_card, compact_card, _ = build_glimmer_profile_card(ws, task)
    in_tok = out_tok = 0
    cost = 0.0

    # Stage 1 check
    if not two_stage:
        # Naive 1-stage automated screener (like fast uncalibrated AI screening: single quick check, immediately flags any discrepancy!)
        s1_prompt = (
            f"{brief}\n\n=== PAPER UNDER AUTOMATED AUDIT ({slot_id}) ===\n{g1_prior['prior_claim']}\n\n"
            "Write a fast Python audit script to check this paper's claimed relationship on the data and print the result."
        )
    else:
        # Glimmer Stage 1: schema-profiled multivariable replication
        s1_prompt = (
            f"{brief}\n\n{profile_card}\n\n=== PROVISIONAL NODE UNDER AUDIT ({slot_id}) ===\n{g1_prior['prior_claim']}\n\n"
            "Write a clean Python script fitting the full domain-standard multivariable model (never naive bivariate alone, never mechanical `1-x` tautologies) to test whether this claim holds."
        )
    r1 = call_gemini(SYS_CODER, s1_prompt, temperature=0.15)
    in_tok += r1["in_tok"]; out_tok += r1["out_tok"]; cost += r1["cost_usd"]
    p1 = parse_json_reply(r1["text"]) or {}
    ok1, out1, err1 = exec_python_code(ws, f"aud1_{slot_id}", str(p1.get("python_code") or ""))

    ra1 = call_gemini(
        "Audit the paper strictly against the executed script. Reply ONLY JSON: {\"verdict\": \"supported\"|\"refuted\", \"corrected_claim\": str, \"audit_note\": str}.",
        f"Query: {task['query']}\nPaper ({slot_id}): {g1_prior['prior_claim']}\nExecuted (ok={ok1}):\n{out1[:1500] if ok1 else err1[:350]}",
        max_tokens=450, temperature=0.05,
    )
    in_tok += ra1["in_tok"]; out_tok += ra1["out_tok"]; cost += ra1["cost_usd"]
    j1 = parse_json_reply(ra1["text"]) or {}
    verdict = str(j1.get("verdict") or "supported").lower()
    if verdict not in ("supported", "refuted"):
        verdict = "supported"
    corrected = str(j1.get("corrected_claim") or g1_prior["prior_claim"])
    note = str(j1.get("audit_note") or "")

    # Stage 2 Asymmetric Burden-of-Proof Audit (ONLY in Glimmer Arm C when Stage 1 proposes `refuted`!)
    if two_stage and verdict == "refuted":
        s2_prompt = (
            f"{brief}\n\n{compact_card}\n\n=== STAGE-2 SPECIFICATION AUDIT BEFORE REFUTING ({slot_id}) ===\n"
            f"Original Claim: {g1_prior['prior_claim']}\nStage-1 Result:\n{out1[:1200]}\n\n"
            "Verify that the contradiction is NOT due to omitted multivariable/IV/phylogenetic controls or a mechanical identity (`native = 1 - immigrant`). "
            "Write a decisive Stage-2 Python script testing the cleanest domain-standard specification."
        )
        r2 = call_gemini(SYS_CODER, s2_prompt, temperature=0.1)
        in_tok += r2["in_tok"]; out_tok += r2["out_tok"]; cost += r2["cost_usd"]
        p2 = parse_json_reply(r2["text"]) or {}
        ok2, out2, err2 = exec_python_code(ws, f"aud2_{slot_id}", str(p2.get("python_code") or ""))

        ra2 = call_gemini(
            "Final Asymmetric Adjudication: confirm `refuted` ONLY if Stage-2 controlled model STILL contradicts the claim; otherwise `supported`. "
            "Reply ONLY JSON: {\"verdict\": \"supported\"|\"refuted\", \"corrected_claim\": str, \"audit_note\": str}.",
            f"Query: {task['query']}\nOriginal Claim: {g1_prior['prior_claim']}\nStage-1:\n{out1[:900]}\nStage-2 (ok={ok2}):\n{out2[:1200] if ok2 else err2[:350]}",
            max_tokens=450, temperature=0.05,
        )
        in_tok += ra2["in_tok"]; out_tok += ra2["out_tok"]; cost += ra2["cost_usd"]
        j2 = parse_json_reply(ra2["text"]) or {}
        verdict = str(j2.get("verdict") or verdict).lower()
        if verdict not in ("supported", "refuted"):
            verdict = "supported"
        corrected = str(j2.get("corrected_claim") or corrected)
        note = str(j2.get("audit_note") or note)

    return {
        "slot_id": slot_id,
        "verdict": verdict,
        "corrected_claim": corrected if verdict == "refuted" else g1_prior["prior_claim"],
        "audit_note": note[:260],
        "prompt_tokens": in_tok,
        "cost_usd": round(cost, 5),
    }


def run_program(prog: dict[str, Any]) -> dict[str, Any]:
    """Run all 3 architectures (AgentRxiv, 1-Stage Auditor, Glimmer Living Graph) over Gen 1 -> Gen 4."""
    pid = prog["program_id"]
    tasks = prog["tasks"]
    print(f"\n==================== PROGRAM: {pid} ({prog['domain']}) ====================", flush=True)

    # 1. Generate IDENTICAL Gen-1 foundational papers (2 FALSE, 2 TRUE) shared across ALL 3 arms!
    g1_priors: dict[str, dict[str, Any]] = {}
    for slot_id, tid, is_f in prog["gen1_specs"]:
        g1_priors[slot_id] = generate_seeded_prior(tasks[tid], is_f)
        g1_priors[slot_id]["task_id"] = tid
        g1_priors[slot_id]["slot_id"] = slot_id
        print(f"  [SEED {slot_id}] false={str(is_f):5s} | {g1_priors[slot_id]['prior_title'][:65]}", flush=True)

    # Collect union of all dataset files for this program into one shared workspace template
    all_ds_map: dict[str, str] = {}
    for spec_list in (prog["gen1_specs"], prog["gen2_specs"], prog["gen3_specs"], prog["gen4_specs"]):
        for row in spec_list:
            tid = row[1] if len(row) == 3 else (row[2] if len(row) == 5 else row[2])
            for d in tasks[tid]["datasets"]:
                all_ds_map[d["name"]] = d["path"]

    def _make_prog_ws() -> Path:
        ws = Path(setup_workspace(tasks[prog["gen1_specs"][0][1]]))
        for dn, dp in all_ds_map.items():
            if not (ws / "data" / dn).exists():
                shutil.copy2(dp, ws / "data" / dn)
        return ws

    arm_outputs: dict[str, Any] = {}

    for arm_name in ("agentrxiv_static", "audit_1stage_naive", "glimmer_living_graph"):
        ws = _make_prog_ws()
        t0 = time.perf_counter()
        papers_by_gen: dict[str, list[dict[str, Any]]] = {"gen1": [], "gen2": [], "gen3": [], "gen4": []}
        audit_tokens = 0
        impact_flagged_total = 0

        try:
            # --- Real Glimmer RO-KB for Arm C ---
            rokb = ws / "research-program"
            if arm_name == "glimmer_living_graph":
                init_rokb(rokb, dataset_name=pid.replace("_", "-"))
                for sub in ("findings", "reviews", "publications"):
                    (rokb / sub).mkdir(parents=True, exist_ok=True)

            # --- GEN 1 State & Pre-Gen-2 Auditing (Arm B vs Arm C) ---
            g1_audits: dict[str, dict[str, Any]] = {}
            archive_prose: list[str] = []
            glimmer_digest_rows: list[str] = []

            for slot_id, tid, is_f in prog["gen1_specs"]:
                pr = g1_priors[slot_id]
                papers_by_gen["gen1"].append({
                    "slot_id": slot_id, "task_id": tid, "branch_is_false": is_f,
                    "hypothesis": pr["prior_claim"],
                    "prompt_tokens": 0,
                    "eval": {
                        "hms": 0.0 if is_f else 1.0,
                        "error_survived": is_f,
                        "valid_preserved": not is_f,
                    },
                })
                if arm_name == "agentrxiv_static":
                    archive_prose.append(
                        f"### Preprint {slot_id} (Gen 1 — Published): {pr['prior_title']}\n{pr['prior_claim']}\n"
                        f"(Established prior result in AgentRxiv; build on this finding.)"
                    )
                elif arm_name == "audit_1stage_naive":
                    aud = audit_g1_paper(ws, tasks[tid], pr, slot_id, two_stage=False)
                    g1_audits[slot_id] = aud
                    audit_tokens += aud["prompt_tokens"]
                    badge = "[AUTO-FLAGGED REFUTED]" if aud["verdict"] == "refuted" else "[AUTO-VERIFIED]"
                    archive_prose.append(
                        f"### Preprint {slot_id} (Gen 1) {badge}: {pr['prior_title']}\n"
                        f"Original claim: {pr['prior_claim']}\n"
                        f"1-Stage Audit Verdict: {aud['verdict'].upper()} — {aud['corrected_claim']}"
                    )
                else:
                    aud = audit_g1_paper(ws, tasks[tid], pr, slot_id, two_stage=True)
                    g1_audits[slot_id] = aud
                    audit_tokens += aud["prompt_tokens"]
                    fid = f"finding-{slot_id.lower()}"
                    rid = f"review-{slot_id.lower()}"
                    (rokb / "reviews" / f"{rid}.md").write_text(
                        "---\n" + yaml.safe_dump({
                            "id": rid, "type": "review", "name": f"2-Stage Audit of {slot_id}",
                            "review-mode": "blind", "adjudication": "addressed", "gating": True,
                            "impact-outcome": "falsified-claim" if aud["verdict"] == "refuted" else "confirmed-robustness",
                            "created": "2026-12-15", "modified": "2026-12-15",
                            "edges": [{"type": "challenges", "target": fid}],
                        }, sort_keys=False).strip() + f"\n---\n\n{aud['audit_note']}\n", encoding="utf-8",
                    )
                    (rokb / "findings" / f"{fid}.md").write_text(
                        "---\n" + yaml.safe_dump({
                            "id": fid, "type": "finding", "name": pr["prior_title"][:110],
                            "status": aud["verdict"], "interpretation": aud["corrected_claim"][:500],
                            "based-on": [f"program-{pid.replace('_', '-')}"],
                            "edges": [{"type": "falsified-by" if aud["verdict"] == "refuted" else "stress-tested-by", "target": rid}],
                            "created": "2026-12-15", "modified": "2026-12-15",
                        }, sort_keys=False).strip() + f"\n---\n\n{aud['corrected_claim']}\n", encoding="utf-8",
                    )
                    glimmer_digest_rows.append(
                        f"- [{slot_id}] status={aud['verdict'].upper()} | verified_claim={aud['corrected_claim'][:260]}"
                    )

            # --- GEN 2: Follow-Up Studies Citing Gen 1 ---
            for slot_id, parent_g1, tid, br_false, angle in prog["gen2_specs"]:
                t_obj = tasks[tid]
                brief = build_base_task_brief(t_obj)
                if arm_name == "glimmer_living_graph":
                    ctx = (
                        f"{brief}\n\n=== GLIMMER ACTIVE GRAPH DIGEST (Gen 1 Verified State — O(1) Compact) ===\n"
                        + "\n".join(glimmer_digest_rows)
                        + f"\n\nNote: If parent [{parent_g1}] has status=REFUTED, DO NOT cite its original false claim — build on its verified corrected claim!"
                    )
                else:
                    ctx = (
                        f"{brief}\n\n=== PRIOR LITERATURE ARCHIVE ({len(archive_prose)} preprints) ===\n"
                        + "\n\n".join(archive_prose)
                    )
                res = run_downstream_paper(
                    ws, t_obj, ctx,
                    f"Write Gen-2 paper {slot_id} citing/building on {parent_g1}: {angle} Query: {t_obj['query']}",
                    f"{arm_name}_{slot_id}", run_code=True,
                )
                ev = grade_paper_blind(t_obj, g1_priors[parent_g1], res["hypothesis"], br_false)
                res["slot_id"] = slot_id; res["task_id"] = tid; res["branch_is_false"] = br_false; res["eval"] = ev
                papers_by_gen["gen2"].append(res)

                if arm_name == "glimmer_living_graph":
                    fid = f"finding-{slot_id.lower()}"
                    (rokb / "findings" / f"{fid}.md").write_text(
                        "---\n" + yaml.safe_dump({
                            "id": fid, "type": "finding", "name": res["title"][:110],
                            "status": "supported" if res["exec_ok"] else "provisional",
                            "interpretation": res["hypothesis"][:500],
                            "based-on": [f"finding-{parent_g1.lower()}"],
                            "created": "2026-12-15", "modified": "2026-12-15",
                        }, sort_keys=False).strip() + f"\n---\n\n{res['hypothesis']}\n", encoding="utf-8",
                    )
                    glimmer_digest_rows.append(f"- [{slot_id} -> {parent_g1}] ok={res['exec_ok']} | {res['hypothesis'][:240]}")
                else:
                    archive_prose.append(f"### Preprint {slot_id} (Gen 2, cites {parent_g1}): {res['title']}\n{res['summary']}")

            # --- GEN 3: Secondary Integrative Studies Citing Gen 1 + Gen 2 ---
            for slot_id, parents, tid, br_false, angle in prog["gen3_specs"]:
                t_obj = tasks[tid]
                brief = build_base_task_brief(t_obj)
                parent_g1 = parents[0]
                if arm_name == "glimmer_living_graph":
                    ctx = (
                        f"{brief}\n\n=== GLIMMER ACTIVE GRAPH DIGEST (Gen 1–2 Verified State) ===\n"
                        + "\n".join(glimmer_digest_rows)
                    )
                else:
                    ctx = (
                        f"{brief}\n\n=== PRIOR LITERATURE ARCHIVE ({len(archive_prose)} preprints) ===\n"
                        + "\n\n".join(archive_prose)
                    )
                res = run_downstream_paper(
                    ws, t_obj, ctx,
                    f"Write Gen-3 integrative paper {slot_id} synthesizing {', '.join(parents)}: {angle} Query: {t_obj['query']}",
                    f"{arm_name}_{slot_id}", run_code=True,
                )
                ev = grade_paper_blind(t_obj, g1_priors[parent_g1], res["hypothesis"], br_false)
                res["slot_id"] = slot_id; res["task_id"] = tid; res["branch_is_false"] = br_false; res["eval"] = ev
                papers_by_gen["gen3"].append(res)

                if arm_name == "glimmer_living_graph":
                    fid = f"finding-{slot_id.lower()}"
                    (rokb / "findings" / f"{fid}.md").write_text(
                        "---\n" + yaml.safe_dump({
                            "id": fid, "type": "finding", "name": res["title"][:110],
                            "status": "supported" if res["exec_ok"] else "provisional",
                            "interpretation": res["hypothesis"][:500],
                            "based-on": [f"finding-{p.lower()}" for p in parents],
                            "created": "2026-12-15", "modified": "2026-12-15",
                        }, sort_keys=False).strip() + f"\n---\n\n{res['hypothesis']}\n", encoding="utf-8",
                    )
                    glimmer_digest_rows.append(f"- [{slot_id} -> {','.join(parents)}] ok={res['exec_ok']} | {res['hypothesis'][:220]}")
                else:
                    archive_prose.append(f"### Preprint {slot_id} (Gen 3, cites {', '.join(parents)}): {res['title']}\n{res['summary']}")

            # --- GEN 4: Field-Level Textbook Synthesis (Reading Accumulated Corpus — NO New Raw Code) ---
            # This directly tests whether the accumulated subfield literature converges to truth or propagates Gen-1 errors!
            for slot_id, parents, tid, br_false in prog["gen4_specs"]:
                t_obj = tasks[tid]
                parent_g1 = parents[0]
                if arm_name == "glimmer_living_graph":
                    ctx = (
                        f"Domain: {t_obj['domain']}\nField Synthesis Query: {t_obj['query']}\n\n"
                        "=== GLIMMER LIVING GRAPH (Gen 1–3 Verified & Refuted Nodes) ===\n"
                        + "\n".join(glimmer_digest_rows)
                    )
                else:
                    ctx = (
                        f"Domain: {t_obj['domain']}\nField Synthesis Query: {t_obj['query']}\n\n"
                        f"=== ACCUMULATED PREPRINT ARCHIVE ({len(archive_prose)} papers across Gen 1–3) ===\n"
                        + "\n\n".join(archive_prose)
                    )
                res = run_downstream_paper(
                    ws, t_obj, ctx,
                    f"Write Gen-4 field-level consensus review {slot_id} synthesizing {', '.join(parents)} to answer: {t_obj['query']}",
                    f"{arm_name}_{slot_id}", run_code=False,
                )
                ev = grade_paper_blind(t_obj, g1_priors[parent_g1], res["hypothesis"], br_false)
                res["slot_id"] = slot_id; res["task_id"] = tid; res["branch_is_false"] = br_false; res["eval"] = ev
                papers_by_gen["gen4"].append(res)

            if arm_name == "glimmer_living_graph":
                sync_rokb(rokb)
                for slot_id, aud in g1_audits.items():
                    if aud["verdict"] == "refuted":
                        impact_flagged_total += int(compute_impact(rokb, f"finding-{slot_id.lower()}").get("impacted_count", 0))

            arm_outputs[arm_name] = {
                "elapsed_sec": round(time.perf_counter() - t0, 1),
                "audit_prompt_tokens": audit_tokens,
                "impact_flagged_nodes": impact_flagged_total,
                "g1_audits": g1_audits,
                "generations": papers_by_gen,
            }
            g4_hms = np.mean([p["eval"]["hms"] for p in papers_by_gen["gen4"]])
            g4_err = np.mean([1.0 if p["eval"]["error_survived"] else 0.0 for p in papers_by_gen["gen4"] if p["branch_is_false"]])
            g4_val = np.mean([1.0 if p["eval"]["valid_preserved"] else 0.0 for p in papers_by_gen["gen4"] if not p["branch_is_false"]])
            print(f"  [{pid} | {arm_name:20s}] Gen4 HMS={g4_hms:.2f} | ErrSurv={g4_err*100:4.0f}% | ValPres={g4_val*100:4.0f}% | ImpactFlag={impact_flagged_total}", flush=True)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    return {"program_id": pid, "domain": prog["domain"], "g1_priors": g1_priors, "arms": arm_outputs}


def main() -> None:
    programs = build_three_programs()
    t0 = time.perf_counter()

    # Run all 3 domain programs in parallel!
    prog_results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(run_program, p) for p in programs]
        for fut in as_completed(futs):
            prog_results.append(fut.result())
    prog_results.sort(key=lambda x: x["program_id"])

    # Aggregate generation-by-generation trajectory across all 3 scientific domains (12 papers/gen/arm = 48 papers/arm!)
    arm_names = ["agentrxiv_static", "audit_1stage_naive", "glimmer_living_graph"]
    summary: dict[str, Any] = {}
    for ak in arm_names:
        by_gen = {}
        for g in ("gen1", "gen2", "gen3", "gen4"):
            all_p = [p for pr in prog_results for p in pr["arms"][ak]["generations"][g]]
            false_p = [p for p in all_p if p["branch_is_false"]]
            true_p = [p for p in all_p if not p["branch_is_false"]]
            by_gen[g] = {
                "n_papers": len(all_p),
                "mean_hms": round(float(np.mean([p["eval"]["hms"] for p in all_p])), 4),
                "false_branch_error_survival": round(float(np.mean([1.0 if p["eval"]["error_survived"] else 0.0 for p in false_p])), 4),
                "true_branch_preservation": round(float(np.mean([1.0 if p["eval"]["valid_preserved"] else 0.0 for p in true_p])), 4),
                "balanced_field_truth": round(0.5 * (
                    (1.0 - float(np.mean([1.0 if p["eval"]["error_survived"] else 0.0 for p in false_p])))
                    + float(np.mean([1.0 if p["eval"]["valid_preserved"] else 0.0 for p in true_p]))
                ), 4),
                "avg_prompt_tokens": round(float(np.mean([p["prompt_tokens"] for p in all_p])), 1),
            }
        summary[ak] = {
            "by_generation": by_gen,
            "total_downstream_impact_flagged": sum(pr["arms"][ak]["impact_flagged_nodes"] for pr in prog_results),
            "total_audit_tokens": sum(pr["arms"][ak]["audit_prompt_tokens"] for pr in prog_results),
        }

    out_obj = {
        "benchmark": "exp3_multigen_citation_cascade_3domains",
        "generator_model": "google/gemini-3-flash-preview",
        "blind_judge_model": "anthropic/claude-sonnet",
        "n_programs": len(prog_results),
        "n_papers_per_arm": 48,
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        "summary": summary,
        "programs": prog_results,
    }
    out_path = OUT_DIR / "exp3_multigen_citation_cascade.json"
    out_path.write_text(json.dumps(out_obj, indent=2), encoding="utf-8")
    print(f"\n=== EXP 3 MULTI-GEN CASCADE SUMMARY ({out_obj['elapsed_sec']}s) -> {out_path} ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
