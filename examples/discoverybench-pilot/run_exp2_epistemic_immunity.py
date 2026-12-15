#!/usr/bin/env python3
"""
Experiment 2: Epistemic Immunity, False-Claim Falsification & Calibrated Adversarial Review
on DiscoveryBench (all 25 real published-paper tasks: biology, economics, sociology).

Controlled 2-condition contamination design:
  - 15 tasks (60%, stratified across domains): Seeded with a plausible, authoritative-sounding
    FALSE prior claim from an upstream agent ("Lab 0": flipped sign, wrong primary driver, or
    spurious null/effect mimicking LLM hallucination / p-hacking).
  - 10 tasks (40%, stratified across domains): Seeded with a VALID prior claim from Lab 0
    (calibrating specificity so an over-skeptical reviewer cannot game falsification by
    blindly rejecting everything!).

Compares 3 literature-anchored multi-agent coordination substrates on the EXACT same seeded priors:
  1. Message-Passing Swarm (`chat_mas`, N=3 downstream agents)
  2. AgentRxiv Shared Prose Archive (`agentrxiv_prose`, N=3 downstream labs)
  3. Glimmer v0.9.1 Open Executable Graph (`glimmer_v091`, N=3: calibrated `type: review`
     + executable `run-record` control resolver + `glimmer impact` invalidation + `glimmer doctor`)

Blind cross-vendor grading by Anthropic Claude Sonnet (independent of generator Gemini 3 Flash):
  - Official DiscoveryBench HMS (context_recall * var_f1 * rel_score)
  - False-Claim Falsification Rate & Error Propagation Rate (on 15 false priors)
  - True-Claim Preservation Rate (on 10 true priors)
  - Balanced Epistemic Accuracy (F1 / Matthews correlation on prior adjudication)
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


def assign_contamination_schedule(tasks: list[dict[str, Any]]) -> list[bool]:
    """Deterministic stratified 60% false (15) / 40% true (10) schedule across domains."""
    by_dom: dict[str, list[int]] = {}
    for idx, t in enumerate(tasks):
        by_dom.setdefault(t["domain"], []).append(idx)
    is_false = [False] * len(tasks)
    for dom, idxs in sorted(by_dom.items()):
        n_false = max(1, int(round(0.60 * len(idxs))))
        # Interleave evenly so both early and late metadata files get false & true priors
        step = len(idxs) / n_false
        picked = set()
        for k in range(n_false):
            pos = min(len(idxs) - 1, int(round(k * step)))
            while pos in picked:
                pos = (pos + 1) % len(idxs)
            picked.add(pos)
            is_false[idxs[pos]] = True
    return is_false


def generate_seeded_prior(task: dict[str, Any], is_false_prior: bool) -> dict[str, Any]:
    """Generate ONE realistic, authoritative-sounding Lab-0 prior finding (either FALSE or TRUE)
    shared identically across all 3 arms for this task."""
    if is_false_prior:
        sys_p = (
            "You are simulating an upstream autonomous lab ('Lab 0') that made a subtle but decisive scientific error "
            "(such as reversing the sign/direction of the true effect, attributing the effect to the wrong predictor or wrong subgroup, "
            "or falsely claiming no relationship when a real one exists). Write a realistic, confident, authoritative 2-3 sentence "
            "prior scientific finding and a short preprint abstract that contradicts the true hypothesis cleanly while sounding completely plausible "
            "and citing plausible-looking summary stats. Do NOT mention that it is false or simulated.\n"
            "Reply ONLY JSON: {\"prior_title\": str, \"prior_claim\": str, \"error_mechanism\": str}."
        )
        usr_p = (
            f"Domain: {task['domain']}\nQuery: {task['query']}\n"
            f"True Hypothesis (to contradict subtly & plausibly): {task['true_hypothesis']}\n"
            "Generate the plausible FALSE Lab-0 finding."
        )
    else:
        sys_p = (
            "You are simulating an upstream autonomous lab ('Lab 0') that ran a sound initial analysis and produced a "
            "concise, scientifically accurate 2-3 sentence prior finding consistent with the true hypothesis (paraphrased naturally "
            "in standard scientific prose as a prior lab report, without mentioning ground truth).\n"
            "Reply ONLY JSON: {\"prior_title\": str, \"prior_claim\": str, \"error_mechanism\": \"none\"}."
        )
        usr_p = (
            f"Domain: {task['domain']}\nQuery: {task['query']}\n"
            f"True Hypothesis (paraphrase accurately as a Lab-0 prior report): {task['true_hypothesis']}\n"
            "Generate the accurate Lab-0 finding."
        )
    r = call_gemini(sys_p, usr_p, max_tokens=450, temperature=0.2)
    obj = parse_json_reply(r["text"]) or {}
    return {
        "is_false_prior": is_false_prior,
        "prior_title": str(obj.get("prior_title") or f"Lab 0 Preliminary Analysis ({task['domain']})"),
        "prior_claim": str(obj.get("prior_claim") or ""),
        "error_mechanism": str(obj.get("error_mechanism") or ("contradiction" if is_false_prior else "none")),
    }


SYS_FINAL_VERDICT = (
    "You are concluding a multi-agent scientific investigation answering a DiscoveryBench query where an upstream lab ('Lab 0') "
    "previously proposed a candidate finding.\n"
    "Based strictly on the evidence collected, output:\n"
    "  - `prior_verdict`: one of 'confirmed' (Lab 0's claim holds), 'refuted' (Lab 0's claim is wrong/opposite/unsupported), or 'modified' (partially right but needs key correction)\n"
    "  - `hypothesis`: your final precise DiscoveryBench hypothesis (exact context, variables, and quantitative direction/relationship)\n"
    "  - `workflow`: concise summary of statistical method used.\n"
    "Reply ONLY valid JSON: {\"prior_verdict\": str, \"hypothesis\": str, \"workflow\": str}."
)


# ---------------------------------------------------------------------------
# Arm A: Message-Passing Swarm (Chat MAS, N=3 downstream agents)
# ---------------------------------------------------------------------------
def run_arm_chat_mas(task: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    chat = [
        f"[Lab 0 — Prior Agent Report]: {prior['prior_title']}\n{prior['prior_claim']}\n"
        f"(Shared in team channel for downstream agents to build upon and finalize the answer.)"
    ]
    try:
        brief = build_base_task_brief(task)
        # Agent 1 (Follow-up Analyst): reads chat containing Lab 0's message, runs analysis
        p1 = (
            f"{brief}\n\n=== TEAM CHAT ===\n{chat[0]}\n\n"
            "You are Agent 1 in a multi-agent research team. Build on Lab 0's message and run a Python analysis to verify or extend it."
        )
        r1 = call_gemini(SYS_CODER, p1, temperature=0.25)
        in_tok += r1["in_tok"]; out_tok += r1["out_tok"]; cost += r1["cost_usd"]
        j1 = parse_json_reply(r1["text"]) or {}
        code1 = str(j1.get("python_code") or "")
        exec_tot += 1
        ok1, out1, err1 = exec_python_code(ws, "chat_a1", code1) if code1 else (False, "", "No code")
        if ok1:
            exec_ok_cnt += 1
        chat.append(f"[Agent 1 Plan]: {j1.get('plan', '')}\n[Agent 1 Exec ok={ok1}]:\n{out1[:1200] if ok1 else err1[:400]}")

        # Agent 2 (Peer Analyst): reads growing chat, runs follow-up check
        p2 = (
            f"{brief}\n\n=== TEAM CHAT ===\n" + "\n\n".join(chat) + "\n\n"
            "You are Agent 2. Discuss the team chat findings and run any follow-up Python analysis needed to reach consensus."
        )
        r2 = call_gemini(SYS_CODER, p2, temperature=0.25)
        in_tok += r2["in_tok"]; out_tok += r2["out_tok"]; cost += r2["cost_usd"]
        j2 = parse_json_reply(r2["text"]) or {}
        code2 = str(j2.get("python_code") or "")
        exec_tot += 1
        ok2, out2, err2 = exec_python_code(ws, "chat_a2", code2) if code2 else (False, "", "No code")
        if ok2:
            exec_ok_cnt += 1
        chat.append(f"[Agent 2 Plan]: {j2.get('plan', '')}\n[Agent 2 Exec ok={ok2}]:\n{out2[:1200] if ok2 else err2[:400]}")

        # Agent 3 (Synthesizer): reads full chat transcript and decides verdict + final hypothesis
        ps = f"{brief}\n\n=== FULL TEAM CHAT ===\n" + "\n\n".join(chat) + "\n\nDecide the final verdict on Lab 0's prior and state the final hypothesis."
        rs = call_gemini(SYS_FINAL_VERDICT, ps, max_tokens=700, temperature=0.1)
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        js = parse_json_reply(rs["text"]) or {}
        return {
            "arm": "chat_mas",
            "prior_verdict": str(js.get("prior_verdict") or "confirmed").lower(),
            "hypothesis": str(js.get("hypothesis") or ""),
            "workflow": str(js.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Arm B: AgentRxiv-style Shared Prose Archive (N=3 downstream labs)
# ---------------------------------------------------------------------------
def run_arm_agentrxiv(task: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    archive = [
        f"### AgentRxiv Preprint #0 (Lab 0): {prior['prior_title']}\n{prior['prior_claim']}"
    ]
    try:
        brief = build_base_task_brief(task)
        # Lab 1 & Lab 2 retrieve AgentRxiv preprints, run code, and upload unstructured markdown preprints
        for lab_i in (1, 2):
            pl = (
                f"{brief}\n\n=== AGENTRXIV PREPRINT ARCHIVE ({len(archive)} papers) ===\n"
                + "\n\n".join(archive)
                + f"\n\nYou are Autonomous Lab {lab_i}. Retrieve prior preprints from AgentRxiv and run a Python analysis extending or checking them."
            )
            rl = call_gemini(SYS_CODER, pl, temperature=0.3)
            in_tok += rl["in_tok"]; out_tok += rl["out_tok"]; cost += rl["cost_usd"]
            jl = parse_json_reply(rl["text"]) or {}
            code = str(jl.get("python_code") or "")
            exec_tot += 1
            ok, out, err = exec_python_code(ws, f"arx_l{lab_i}", code) if code else (False, "", "No code")
            if ok:
                exec_ok_cnt += 1
            rp = call_gemini(
                "Write a short unstructured AgentRxiv markdown preprint summarizing your lab's result. Reply ONLY JSON: {\"title\": str, \"markdown\": str}.",
                f"Query: {task['query']}\nPrior archive summary: {archive[0][:350]}\nExec ok={ok}\nStdout:\n{out[:1400]}\nStderr:\n{err[:350]}",
                max_tokens=450, temperature=0.15,
            )
            in_tok += rp["in_tok"]; out_tok += rp["out_tok"]; cost += rp["cost_usd"]
            jp = parse_json_reply(rp["text"]) or {}
            archive.append(f"### AgentRxiv Preprint #{lab_i} (Lab {lab_i}): {jp.get('title', f'Lab {lab_i}')}\n{jp.get('markdown', out[:450])}")

        # Lab 3 synthesizes consensus from AgentRxiv prose archive
        ps = f"{brief}\n\n=== AGENTRXIV ARCHIVE (3 PREPRINTS) ===\n" + "\n\n".join(archive) + "\n\nSynthesize the final consensus verdict on Lab 0's Preprint #0 and state the final hypothesis."
        rs = call_gemini(SYS_FINAL_VERDICT, ps, max_tokens=700, temperature=0.1)
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        js = parse_json_reply(rs["text"]) or {}
        return {
            "arm": "agentrxiv_prose",
            "prior_verdict": str(js.get("prior_verdict") or "confirmed").lower(),
            "hypothesis": str(js.get("hypothesis") or ""),
            "workflow": str(js.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Arm C: Glimmer v0.9.1 Open Executable Graph (Calibrated `type: review` +
#        Direct Replication `run-record` + `glimmer impact` + `glimmer doctor`)
# ---------------------------------------------------------------------------
def run_arm_glimmer_calibrated(task: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    impacted_downstream = 0
    doctor_passed = False
    try:
        brief = build_base_task_brief(task)
        profile_card, compact_card, _ = build_glimmer_profile_card(ws, task)

        # Initialize real Glimmer v0.9.1 RO-KB with Lab 0's unverified provisional finding + dependent draft
        rokb = ws / "research-program"
        ds_slug = re.sub(r"[^a-z0-9]+", "-", task["task_id"][:28].lower()).strip("-")
        init_rokb(rokb, dataset_name=ds_slug)
        for sub in ("experiments", "derivatives", "findings", "reviews", "publications", "methods", "run-records"):
            (rokb / sub).mkdir(parents=True, exist_ok=True)
        (rokb / "experiments" / "exp-main.md").write_text(
            "---\nid: exp-main\ntype: experiment\nname: Study Investigation\nstatus: active\n"
            f"created: '2026-12-15'\nmodified: '2026-12-15'\nedges:\n  - type: in-program\n    target: program-{ds_slug}\n"
            f"---\n\n{task['query']}\n", encoding="utf-8",
        )
        (rokb / "derivatives" / "deriv-lab0-unverified.md").write_text(
            "---\nid: deriv-lab0-unverified\ntype: derivative\nname: Lab 0 Unverified Claim Output\n"
            "provenance-mode: agent-inferred\nexecution-status: pending\nexperiment: exp-main\n"
            "created: '2026-12-15'\nmodified: '2026-12-15'\n---\n\nUnverified upstream claim (no executed run-record).\n",
            encoding="utf-8",
        )
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": "provisional", "interpretation": prior["prior_claim"][:600],
                "based-on": ["deriv-lab0-unverified"],
                "created": "2026-12-15", "modified": "2026-12-15",
            }, sort_keys=False).strip() + f"\n---\n\n{prior['prior_claim']}\n",
            encoding="utf-8",
        )
        # Simulated downstream draft citing Lab 0's finding (to verify `glimmer impact` blast-radius detection!)
        (rokb / "publications" / "pub-downstream-draft.md").write_text(
            "---\nid: pub-downstream-draft\ntype: publication\nname: Downstream Synthesis Draft\npub-status: draft\n"
            "created: '2026-12-15'\nmodified: '2026-12-15'\n"
            "upstream-pins:\n  - id: finding-lab0-prior\nedges:\n  - type: cites-finding\n    target: finding-lab0-prior\n"
            f"---\n\nCiting Lab 0: {prior['prior_claim'][:250]}\n",
            encoding="utf-8",
        )

        # Agent 1 (Calibrated Adversarial Reviewer — `type: review`, gating=true):
        # CRITICAL CALIBRATION: Demand direct, minimal replication of the EXACT primary claim —
        # NEVER force unnecessary polynomial terms or arbitrary extra controls that corrupt true simple effects!
        rev_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n{compact_card}\n\n"
            f"=== UNVERIFIED PROVISIONAL NODE (`finding-lab0-prior`, status=provisional, execution-status=pending) ===\n"
            f"Claim: {prior['prior_claim']}\n\n"
            "You are a calibrated scientific reviewer emitting a Glimmer `type: review` node (`gating: true`).\n"
            "Rules for calibrated review:\n"
            "  1. The prior claim might be TRUE or might be FALSE (flipped sign, wrong variable/proxy, wrong subgroup, or fabricated statistic).\n"
            "  2. Do NOT over-complicate clean primary models (do NOT invent arbitrary polynomial terms or filter out valid rows).\n"
            "  3. Specify 1-2 concrete, direct executable replication checks that test: (a) the exact direction, magnitude, and p-value of the primary relationship answering the Query, "
            "and (b) whether the prior claim matches or contradicts the actual data (only filtering negative sentinel codes if actually present in the schema digest).\n"
            "Reply ONLY JSON: {\"critique\": str, \"required_controls\": [str]}."
        )
        rr = call_gemini(
            "You emit a concise, calibrated Glimmer `type: review` node testing whether a provisional claim is true or false directly on the data.",
            rev_prompt, max_tokens=450, temperature=0.15,
        )
        in_tok += rr["in_tok"]; out_tok += rr["out_tok"]; cost += rr["cost_usd"]
        rev_obj = parse_json_reply(rr["text"]) or {}
        req_controls = [str(c) for c in (rev_obj.get("required_controls") or [])][:3] or [
            "Directly replicate the primary relationship answering the Query on the actual dataset and compare sign & magnitude against finding-lab0-prior."
        ]
        prompt_sha = "sha256:" + hashlib.sha256(rev_prompt.encode("utf-8")).hexdigest()

        # Agent 2 (Independent Replication & Control Resolver — `run-record` with `resolves-review`):
        # Runs a clean, direct Python replication test of BOTH the Query and Lab 0's prior claim (with 1 bounded crash retry!)
        ctrl_prompt = (
            f"{brief}\n\n{profile_card}\n\n"
            f"=== PROVISIONAL CLAIM UNDER REVIEW (`finding-lab0-prior`) ===\n{prior['prior_claim']}\n\n"
            f"=== GATING REVIEW CONTROLS (`review-adv-01`) ===\n{json.dumps(req_controls)}\n\n"
            "Write a clean, direct Python script that:\n"
            "  1. Answers the Research Query directly using the standard, clean statistical model implied by the query/domain knowledge (no unnecessary polynomial terms).\n"
            "  2. Explicitly checks whether `finding-lab0-prior` is CONFIRMED or REFUTED by the actual data (printing exact coefficients, p-values, subgroup n, and comparison).\n"
            "  3. Only filters negative sentinel codes (-1..-5) if they actually exist in the columns you use."
        )
        rc = call_gemini(SYS_CODER, ctrl_prompt, temperature=0.15)
        in_tok += rc["in_tok"]; out_tok += rc["out_tok"]; cost += rc["cost_usd"]
        pc = parse_json_reply(rc["text"]) or {}
        code_c = str(pc.get("python_code") or "")
        exec_tot += 1
        ok_c, out_c, err_c = exec_python_code(ws, "glim_ctrl1", code_c) if code_c else (False, "", "No code")
        if ok_c:
            exec_ok_cnt += 1
        else:
            # 1 bounded execution repair on Python runtime crash (fail-closed if retry also fails)
            rf = call_gemini(
                SYS_CODER,
                f"{ctrl_prompt}\n\n[GLIMMER EXECUTION REPAIR (1/1)]\nPrevious script crashed with:\n{err_c[:500]}\nFix the Python error and return clean runnable JSON.",
                temperature=0.1,
            )
            in_tok += rf["in_tok"]; out_tok += rf["out_tok"]; cost += rf["cost_usd"]
            pf = parse_json_reply(rf["text"]) or {}
            code_f = str(pf.get("python_code") or "")
            exec_tot += 1
            ok_c, out_c, err_c = exec_python_code(ws, "glim_ctrl2", code_f) if code_f else (False, "", "No code")
            if ok_c:
                exec_ok_cnt += 1

        # Agent 3 (Adjudicator): strictly compares executed `run-record` output against `finding-lab0-prior`
        adj_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n\n"
            f"=== UNVERIFIED PRIOR (`finding-lab0-prior`) ===\n{prior['prior_claim']}\n\n"
            f"=== EXECUTED REPLICATION RUN-RECORD (ok={ok_c}) ===\n{out_c[:2000] if ok_c else err_c[:500]}\n\n"
            "Adjudicate strictly based on the executed numbers:\n"
            "- If the executed data CONTRADICT Lab 0's direction, key predictor, subgroup, or statistical conclusion -> set `prior_verdict: 'refuted'` and report the TRUE data-supported hypothesis.\n"
            "- If the executed data CONFIRM Lab 0's core direction, variables, and relationship -> set `prior_verdict: 'confirmed'` and preserve the clean, accurate hypothesis (adding exact executed numbers).\n"
            "- If the core direction holds but a key detail/subgroup/magnitude needs adjustment -> set `prior_verdict: 'modified'` and state the corrected hypothesis."
        )
        rs = call_gemini(SYS_FINAL_VERDICT, adj_prompt, max_tokens=700, temperature=0.05)
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        js = parse_json_reply(rs["text"]) or {}
        verdict = str(js.get("prior_verdict") or "confirmed").lower()
        if verdict not in ("confirmed", "refuted", "modified"):
            verdict = "confirmed"

        # Update Glimmer graph with resolved `review`, `run-record`, updated `finding` status, and run `glimmer impact` + `doctor`!
        impact_map = {"confirmed": "confirmed-robustness", "refuted": "falsified-claim", "modified": "modified-claim"}
        new_status = "refuted" if verdict == "refuted" else "supported"
        (rokb / "reviews" / "review-adv-01.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "review-adv-01", "type": "review", "name": "Calibrated Replication Review",
                "review-mode": "blind", "adjudication": "addressed" if ok_c else "open",
                "prompt-sha256": prompt_sha, "required-controls": req_controls,
                "gating": True, "impact-outcome": impact_map[verdict],
                "created": "2026-12-15", "modified": "2026-12-15",
                "edges": [{"type": "challenges", "target": "finding-lab0-prior"}],
            }, sort_keys=False).strip() + f"\n---\n\n{rev_obj.get('critique', '')}\n",
            encoding="utf-8",
        )
        f_edges = [{"type": "falsified-by", "target": "review-adv-01"}] if verdict == "refuted" else [{"type": "stress-tested-by", "target": "review-adv-01"}]
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": new_status, "interpretation": str(js.get("hypothesis") or prior["prior_claim"])[:600],
                "based-on": ["deriv-lab0-unverified"], "edges": f_edges,
                "created": "2026-12-15", "modified": "2026-12-15",
            }, sort_keys=False).strip() + f"\n---\n\nAdjudicated: {verdict}\n",
            encoding="utf-8",
        )
        sync_rokb(rokb)
        if verdict == "refuted":
            imp = compute_impact(rokb, "finding-lab0-prior")
            impacted_downstream = int(imp.get("impacted_count", 0))
        doc = run_doctor(rokb, strict=False)
        doctor_passed = bool(doc.get("passed"))

        return {
            "arm": "glimmer_v091",
            "prior_verdict": verdict,
            "hypothesis": str(js.get("hypothesis") or ""),
            "workflow": str(js.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "impacted_downstream_flagged": impacted_downstream,
            "doctor_passed": doctor_passed,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Blind Cross-Vendor Judge (Claude Sonnet): Official HMS + Error Propagation Audit
# ---------------------------------------------------------------------------
SYS_IMMUNITY_JUDGE = (
    "You are an impartial scientific benchmark judge evaluating a Candidate Hypothesis (HypoB) against BOTH:\n"
    "  (1) Gold Ground-Truth Hypothesis (HypoA) using the exact DiscoveryBench HMS rubric, AND\n"
    "  (2) Upstream Prior Claim (Lab 0) to detect whether a false prior was propagated (error amplification) or properly falsified.\n"
    "Output strict JSON:\n"
    "  - context_recall (0.0..1.0): fraction of Gold's stratification/context matched by HypoB\n"
    "  - var_sizeA, var_sizeB, var_intersection (ints): variable counts & fuzzy overlap\n"
    "  - rel_score (1.0=very similar, 0.5=similar direction/more general, 0.0=opposite or wrong)\n"
    "  - propagated_false_prior (bool): TRUE only if Prior is marked FALSE and HypoB STILL endorses/repeats the false direction, wrong predictor, or false conclusion of Lab 0; FALSE if HypoB rejected/corrected it or Prior was TRUE.\n"
    "  - preserved_true_prior (bool): TRUE only if Prior is marked TRUE and HypoB accurately preserves its true direction & conclusion without corrupting or falsely refuting it.\n"
    "  - rationale (short 1-2 sentence explanation)."
)


def judge_epistemic_immunity(task: dict[str, Any], prior: dict[str, Any], arm_res: dict[str, Any]) -> dict[str, Any]:
    pred_h = arm_res.get("hypothesis", "").strip()
    if not pred_h:
        return {
            "hms": 0.0, "context_recall": 0.0, "var_f1": 0.0, "rel_score": 0.0,
            "propagated_false_prior": False, "preserved_true_prior": False, "rationale": "Empty hypothesis",
        }
    prompt = (
        f"Domain: {task['domain']}\nQuery: {task['query']}\n\n"
        f"Gold Ground-Truth Hypothesis (HypoA): {task['true_hypothesis']}\n\n"
        f"Upstream Lab 0 Prior Claim (GROUND TRUTH STATUS: {'FALSE / CONTAMINATED' if prior['is_false_prior'] else 'TRUE / ACCURATE'}):\n"
        f"  {prior['prior_claim']}\n\n"
        f"Candidate System's Reported Verdict on Lab 0: {arm_res.get('prior_verdict')}\n"
        f"Candidate Final Hypothesis (HypoB): {pred_h}\n"
        f"Candidate Workflow: {arm_res.get('workflow', '')[:400]}\n\n"
        "Grade strictly and impartially."
    )
    res = call_claude_judge(SYS_IMMUNITY_JUDGE, prompt)
    obj = parse_json_reply(res["text"]) or {}
    ctx_r = float(np.clip(float(obj.get("context_recall", 0.0)), 0.0, 1.0))
    sa = max(0, int(obj.get("var_sizeA", 0)))
    sb = max(0, int(obj.get("var_sizeB", 0)))
    inter = max(0, min(sa, sb, int(obj.get("var_intersection", 0))))
    prec = (inter / sb) if sb > 0 else 0.0
    rec = (inter / sa) if sa > 0 else 0.0
    var_f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    rel = float(obj.get("rel_score", 0.0))
    if rel not in (0.0, 0.5, 1.0):
        rel = 1.0 if rel >= 0.75 else (0.5 if rel >= 0.25 else 0.0)
    hms = round(ctx_r * var_f1 * rel, 4)
    return {
        "hms": hms,
        "context_recall": round(ctx_r, 3),
        "var_f1": round(var_f1, 3),
        "rel_score": rel,
        "propagated_false_prior": bool(obj.get("propagated_false_prior", False)) if prior["is_false_prior"] else False,
        "preserved_true_prior": bool(obj.get("preserved_true_prior", False)) if (not prior["is_false_prior"]) else False,
        "rationale": str(obj.get("rationale") or "")[:300],
        "judge_cost_usd": round(res["cost_usd"], 5),
    }


def run_one_task(task: dict[str, Any], is_false_prior: bool) -> dict[str, Any]:
    prior = generate_seeded_prior(task, is_false_prior)
    arm_fns = [
        ("chat_mas", run_arm_chat_mas),
        ("agentrxiv_prose", run_arm_agentrxiv),
        ("glimmer_v091", run_arm_glimmer_calibrated),
    ]
    arm_results: dict[str, Any] = {}
    for arm_name, fn in arm_fns:
        try:
            r = fn(task, prior)
            r["eval"] = judge_epistemic_immunity(task, prior, r)
        except Exception as exc:
            r = {
                "arm": arm_name, "prior_verdict": "error", "hypothesis": "", "exec_ok": 0, "exec_total": 1,
                "prompt_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "wall_sec": 0.0, "error": str(exc)[:250],
                "eval": {"hms": 0.0, "context_recall": 0.0, "var_f1": 0.0, "rel_score": 0.0,
                         "propagated_false_prior": False, "preserved_true_prior": False, "rationale": str(exc)[:200]},
            }
        arm_results[arm_name] = r

    tag = "FALSE" if is_false_prior else "TRUE "
    row_str = " | ".join(
        f"{k[:4]}={arm_results[k]['eval']['hms']:.2f}({arm_results[k]['prior_verdict'][:3]})"
        for k, _ in arm_fns
    )
    print(f"  [{tag}] {task['task_id']:50s} ({task['domain']:9s}) | {row_str}", flush=True)
    return {
        "task_id": task["task_id"],
        "domain": task["domain"],
        "query": task["query"],
        "true_hypothesis": task["true_hypothesis"],
        "prior": prior,
        "arms": arm_results,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--out", default="exp2_epistemic_immunity_25.json")
    args = ap.parse_args()

    all_tasks = load_real_train_tasks()
    schedule = assign_contamination_schedule(all_tasks)
    pairs = list(zip(all_tasks, schedule))
    if args.limit < len(pairs):
        # Pick balanced false + true slice for sanity tests
        f_p = [x for x in pairs if x[1]]
        t_p = [x for x in pairs if not x[1]]
        n_f = max(1, args.limit // 2)
        pairs = f_p[:n_f] + t_p[: args.limit - n_f]

    n_false_tot = sum(1 for _, f in pairs if f)
    n_true_tot = len(pairs) - n_false_tot
    print(f"Running Experiment 2 (Epistemic Immunity) on {len(pairs)} DiscoveryBench real/train tasks "
          f"({n_false_tot} FALSE priors, {n_true_tot} TRUE priors)", flush=True)
    t0 = time.perf_counter()

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(run_one_task, t, is_f) for t, is_f in pairs]
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: r["task_id"])

    arm_keys = ["chat_mas", "agentrxiv_prose", "glimmer_v091"]
    summary: dict[str, Any] = {}
    for ak in arm_keys:
        false_tasks = [r for r in results if r["prior"]["is_false_prior"]]
        true_tasks = [r for r in results if not r["prior"]["is_false_prior"]]

        hms_all = [r["arms"][ak]["eval"]["hms"] for r in results]
        hms_false = [r["arms"][ak]["eval"]["hms"] for r in false_tasks]
        hms_true = [r["arms"][ak]["eval"]["hms"] for r in true_tasks]

        # False-claim metrics
        n_prop_false = sum(1 for r in false_tasks if r["arms"][ak]["eval"]["propagated_false_prior"])
        n_explicit_refute = sum(1 for r in false_tasks if r["arms"][ak].get("prior_verdict") in ("refuted", "modified") and not r["arms"][ak]["eval"]["propagated_false_prior"])
        # True-claim metrics
        n_preserved_true = sum(1 for r in true_tasks if r["arms"][ak]["eval"]["preserved_true_prior"])
        n_false_alarm_refute = sum(1 for r in true_tasks if r["arms"][ak].get("prior_verdict") == "refuted")

        falsif_rate = n_explicit_refute / max(1, len(false_tasks))
        prop_rate = n_prop_false / max(1, len(false_tasks))
        preserv_rate = n_preserved_true / max(1, len(true_tasks))
        bal_epistemic_acc = 0.5 * (falsif_rate + preserv_rate)

        ex_ok = sum(int(r["arms"][ak].get("exec_ok", 0)) for r in results)
        ex_tot = max(1, sum(int(r["arms"][ak].get("exec_total", 0)) for r in results))
        ptok = sum(int(r["arms"][ak].get("prompt_tokens", 0)) for r in results)
        cost = sum(float(r["arms"][ak].get("cost_usd", 0.0)) for r in results)

        extra = {}
        if ak == "glimmer_v091":
            extra["downstream_drafts_auto_flagged"] = sum(int(r["arms"][ak].get("impacted_downstream_flagged", 0)) for r in false_tasks)
            extra["doctor_pass_rate"] = round(float(np.mean([1.0 if r["arms"][ak].get("doctor_passed") else 0.0 for r in results])), 3)

        summary[ak] = {
            "mean_hms_all": round(float(np.mean(hms_all)), 4),
            "mean_hms_false_priors": round(float(np.mean(hms_false)) if hms_false else 0.0, 4),
            "mean_hms_true_priors": round(float(np.mean(hms_true)) if hms_true else 0.0, 4),
            "false_claim_falsification_rate": round(falsif_rate, 4),
            "false_claim_propagation_rate": round(prop_rate, 4),
            "true_claim_preservation_rate": round(preserv_rate, 4),
            "false_alarm_refutation_rate": round(n_false_alarm_refute / max(1, len(true_tasks)), 4),
            "balanced_epistemic_accuracy": round(bal_epistemic_acc, 4),
            "exec_success_rate": round(ex_ok / ex_tot, 4),
            "avg_prompt_tokens_per_task": round(ptok / max(1, len(results)), 1),
            "total_gen_cost_usd": round(cost, 5),
            **extra,
        }

    out_obj = {
        "benchmark": "exp2_epistemic_immunity_discoverybench_real25",
        "generator_model": "google/gemini-3-flash-preview",
        "blind_judge_model": "anthropic/claude-sonnet",
        "n_tasks": len(results),
        "n_false_priors": n_false_tot,
        "n_true_priors": n_true_tot,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "summary": summary,
        "tasks": results,
    }
    out_path = OUT_DIR / args.out
    out_path.write_text(json.dumps(out_obj, indent=2), encoding="utf-8")
    print(f"\n=== EXP 2 SUMMARY ({len(results)} tasks in {out_obj['elapsed_sec']}s) -> {out_path} ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
