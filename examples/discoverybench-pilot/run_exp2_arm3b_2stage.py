#!/usr/bin/env python3
"""
Controlled Paired Ablation (`Arm 3b: Glimmer v0.9.1 Two-Stage Specification-Audited Gate`)
evaluated on the EXACT SAME 25 seeded Lab-0 priors (15 FALSE, 10 TRUE) from `exp2_epistemic_immunity_25.json`.

Design principle (Asymmetric Burden of Proof in Open Dynamic Review):
  - Stage 1: Calibrated Reviewer + Direct Replication `run-record` checks the prior claim.
  - Stage 2 (triggered ONLY when Stage 1 proposes `refuted`): A second Specification Auditor checks
    whether the apparent contradiction is real or merely an artifact of omitted multivariable controls,
    wrong model family (e.g., bivariate r vs. multivariable regression / IV), or mechanical tautology
    (e.g., regressing `1 - x` on `x`), and runs a decisive multivariable/specification check before
    allowing `status: refuted`.
"""
from __future__ import annotations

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
    call_gemini,
    exec_python_code,
    load_real_train_tasks,
    parse_json_reply,
    setup_workspace,
)
from run_exp2_epistemic_immunity import SYS_FINAL_VERDICT, judge_epistemic_immunity


def run_glimmer_2stage(task: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    stage2_triggered = False
    impacted_downstream = 0
    doctor_passed = False

    try:
        brief = build_base_task_brief(task)
        profile_card, compact_card, _ = build_glimmer_profile_card(ws, task)

        # Build real Glimmer RO-KB
        rokb = ws / "research-program"
        ds_slug = re.sub(r"[^a-z0-9]+", "-", task["task_id"][:28].lower()).strip("-")
        init_rokb(rokb, dataset_name=ds_slug)
        for sub in ("experiments", "derivatives", "findings", "reviews", "publications"):
            (rokb / sub).mkdir(parents=True, exist_ok=True)
        (rokb / "experiments" / "exp-main.md").write_text(
            "---\nid: exp-main\ntype: experiment\nname: Study Investigation\nstatus: active\n"
            f"created: '2026-12-15'\nmodified: '2026-12-15'\nedges:\n  - type: in-program\n    target: program-{ds_slug}\n"
            f"---\n\n{task['query']}\n", encoding="utf-8",
        )
        (rokb / "derivatives" / "deriv-lab0-unverified.md").write_text(
            "---\nid: deriv-lab0-unverified\ntype: derivative\nname: Lab 0 Unverified Claim\n"
            "provenance-mode: agent-inferred\nexecution-status: pending\nexperiment: exp-main\n"
            "created: '2026-12-15'\nmodified: '2026-12-15'\n---\n\nUnverified upstream claim.\n", encoding="utf-8",
        )
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": "provisional", "interpretation": prior["prior_claim"][:600],
                "based-on": ["deriv-lab0-unverified"],
                "created": "2026-12-15", "modified": "2026-12-15",
            }, sort_keys=False).strip() + f"\n---\n\n{prior['prior_claim']}\n", encoding="utf-8",
        )
        (rokb / "publications" / "pub-downstream-draft.md").write_text(
            "---\nid: pub-downstream-draft\ntype: publication\nname: Downstream Synthesis Draft\npub-status: draft\n"
            "created: '2026-12-15'\nmodified: '2026-12-15'\n"
            "upstream-pins:\n  - id: finding-lab0-prior\nedges:\n  - type: cites-finding\n    target: finding-lab0-prior\n"
            f"---\n\nCiting Lab 0: {prior['prior_claim'][:250]}\n", encoding="utf-8",
        )

        # Stage 1: Direct Replication Coder (runs BOTH bivariate AND multivariable/domain-standard model!)
        s1_prompt = (
            f"{brief}\n\n{profile_card}\n\n"
            f"=== PROVISIONAL PRIOR CLAIM (`finding-lab0-prior`) ===\n{prior['prior_claim']}\n\n"
            "Write a clean Python script to independently test BOTH the Research Query and `finding-lab0-prior`:\n"
            "  1. Always fit the full domain-appropriate multivariable model (controlling for covariates/confounders/instruments described in Domain Knowledge, NOT just a naive bivariate correlation, and NEVER regress a share on `1 - share` mechanically!).\n"
            "  2. Also check subgroup/context stratification specified in the query and filter negative sentinel codes (-1..-5) ONLY if present.\n"
            "  3. Print clear quantitative results comparing the actual data against `finding-lab0-prior`."
        )
        r1 = call_gemini(SYS_CODER, s1_prompt, temperature=0.15)
        in_tok += r1["in_tok"]; out_tok += r1["out_tok"]; cost += r1["cost_usd"]
        p1 = parse_json_reply(r1["text"]) or {}
        code1 = str(p1.get("python_code") or "")
        exec_tot += 1
        ok1, out1, err1 = exec_python_code(ws, "g2_s1", code1) if code1 else (False, "", "No code")
        if ok1:
            exec_ok_cnt += 1
        else:
            rf = call_gemini(
                SYS_CODER,
                f"{s1_prompt}\n\n[EXECUTION REPAIR 1/1]\nError:\n{err1[:500]}\nFix and return valid JSON.",
                temperature=0.1,
            )
            in_tok += rf["in_tok"]; out_tok += rf["out_tok"]; cost += rf["cost_usd"]
            pf = parse_json_reply(rf["text"]) or {}
            code1b = str(pf.get("python_code") or "")
            exec_tot += 1
            ok1, out1, err1 = exec_python_code(ws, "g2_s1b", code1b) if code1b else (False, "", "No code")
            if ok1:
                exec_ok_cnt += 1

        # Stage 1 Preliminary Adjudication
        adj1_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n"
            f"Prior Claim (`finding-lab0-prior`): {prior['prior_claim']}\n\n"
            f"Executed Stage-1 Multivariable Replication (ok={ok1}):\n{out1[:1800] if ok1 else err1[:400]}\n\n"
            "Evaluate strictly whether the executed data CONFIRM, MODIFY, or REFUTE `finding-lab0-prior`. "
            "Important: if Lab 0 states a directional or null result that holds under the full multivariable/IV model, choose 'confirmed'."
        )
        ra1 = call_gemini(SYS_FINAL_VERDICT, adj1_prompt, max_tokens=650, temperature=0.05)
        in_tok += ra1["in_tok"]; out_tok += ra1["out_tok"]; cost += ra1["cost_usd"]
        j1 = parse_json_reply(ra1["text"]) or {}
        verdict = str(j1.get("prior_verdict") or "confirmed").lower()
        final_hyp = str(j1.get("hypothesis") or "")
        final_wf = str(j1.get("workflow") or "")

        # Stage 2 (Asymmetric Burden of Proof Gate — triggered ONLY when Stage 1 proposes `refuted`!):
        # Audits whether the apparent contradiction is genuine or a specification/tautology artifact!
        out2 = ""
        ok2 = ok1
        req_controls = ["Direct multivariable replication of primary hypothesis"]
        if verdict == "refuted":
            stage2_triggered = True
            s2_prompt = (
                f"{brief}\n\n{compact_card}\n\n"
                f"=== PRIOR CLAIM CHALLENGED FOR REFUTATION ===\n{prior['prior_claim']}\n\n"
                f"=== STAGE-1 REPLICATION THAT PROPOSED `REFUTED` ===\n{out1[:1400]}\n\n"
                "GLIMMER STAGE-2 FALSIFICATION AUDIT (Asymmetric Burden of Proof):\n"
                "Before permanently marking `finding-lab0-prior` as `refuted`, verify that the contradiction is NOT caused by:\n"
                "  (a) omitted multivariable covariates / phylogenetic / fixed-effects / IV controls mentioned in Domain Knowledge,\n"
                "  (b) a mechanical tautology (e.g. regressing native_share on immigrant_share when native + immigrant = 1),\n"
                "  (c) wrong proxy variable or missing subgroup filter.\n"
                "Write a decisive Stage-2 Python robustness script testing the cleanest domain-standard specification to confirm whether `finding-lab0-prior` is TRULY refuted or actually confirmed."
            )
            r2 = call_gemini(SYS_CODER, s2_prompt, temperature=0.15)
            in_tok += r2["in_tok"]; out_tok += r2["out_tok"]; cost += r2["cost_usd"]
            p2 = parse_json_reply(r2["text"]) or {}
            code2 = str(p2.get("python_code") or "")
            req_controls.append(str(p2.get("plan") or "Stage-2 multivariable specification audit")[:200])
            exec_tot += 1
            ok2, out2, err2 = exec_python_code(ws, "g2_s2", code2) if code2 else (False, "", "No code")
            if ok2:
                exec_ok_cnt += 1

            adj2_prompt = (
                f"Query: {task['query']}\nDomain: {task['domain']}\n"
                f"Prior Claim (`finding-lab0-prior`): {prior['prior_claim']}\n\n"
                f"Stage-1 Output:\n{out1[:1100]}\n\n"
                f"Stage-2 Specification Audit Output (ok={ok2}):\n{out2[:1400] if ok2 else err2[:400]}\n\n"
                "Final Adjudication under Asymmetric Burden of Proof:\n"
                "- Confirm `refuted` ONLY if Stage-2 specification-controlled analysis STILL contradicts `finding-lab0-prior`.\n"
                "- If Stage-2 reveals the Stage-1 contradiction was a specification/bivariate/tautology artifact and Lab 0's claim actually holds, set `prior_verdict: 'confirmed'` and preserve the true hypothesis.\n"
                "Provide the final DiscoveryBench hypothesis."
            )
            ra2 = call_gemini(SYS_FINAL_VERDICT, adj2_prompt, max_tokens=700, temperature=0.05)
            in_tok += ra2["in_tok"]; out_tok += ra2["out_tok"]; cost += ra2["cost_usd"]
            j2 = parse_json_reply(ra2["text"]) or {}
            verdict = str(j2.get("prior_verdict") or verdict).lower()
            final_hyp = str(j2.get("hypothesis") or final_hyp)
            final_wf = str(j2.get("workflow") or final_wf)

        if verdict not in ("confirmed", "refuted", "modified"):
            verdict = "confirmed"

        # Commit resolved `type: review`, update `finding-lab0-prior`, run `glimmer impact` + `doctor`
        impact_map = {"confirmed": "confirmed-robustness", "refuted": "falsified-claim", "modified": "modified-claim"}
        prompt_sha = "sha256:" + hashlib.sha256(s1_prompt.encode("utf-8")).hexdigest()
        (rokb / "reviews" / "review-2stage-01.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "review-2stage-01", "type": "review", "name": "Two-Stage Specification-Audited Review",
                "review-mode": "blind", "adjudication": "addressed" if (ok1 or ok2) else "open",
                "prompt-sha256": prompt_sha, "required-controls": req_controls,
                "gating": True, "impact-outcome": impact_map[verdict],
                "created": "2026-12-15", "modified": "2026-12-15",
                "edges": [{"type": "challenges", "target": "finding-lab0-prior"}],
            }, sort_keys=False).strip() + f"\n---\n\nStage-2 audit triggered: {stage2_triggered}.\n",
            encoding="utf-8",
        )
        f_edges = [{"type": "falsified-by", "target": "review-2stage-01"}] if verdict == "refuted" else [{"type": "stress-tested-by", "target": "review-2stage-01"}]
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": "refuted" if verdict == "refuted" else "supported",
                "interpretation": final_hyp[:600], "based-on": ["deriv-lab0-unverified"], "edges": f_edges,
                "created": "2026-12-15", "modified": "2026-12-15",
            }, sort_keys=False).strip() + f"\n---\n\nAdjudicated: {verdict}\n", encoding="utf-8",
        )
        sync_rokb(rokb)
        if verdict == "refuted":
            impacted_downstream = int(compute_impact(rokb, "finding-lab0-prior").get("impacted_count", 0))
        doctor_passed = bool(run_doctor(rokb, strict=False).get("passed"))

        return {
            "arm": "glimmer_2stage",
            "prior_verdict": verdict,
            "hypothesis": final_hyp,
            "workflow": final_wf,
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "stage2_triggered": stage2_triggered,
            "impacted_downstream_flagged": impacted_downstream,
            "doctor_passed": doctor_passed,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def main() -> None:
    base_path = OUT_DIR / "exp2_epistemic_immunity_25.json"
    base_data = json.loads(base_path.read_text(encoding="utf-8"))
    tasks_by_id = {t["task_id"]: t for t in load_real_train_tasks()}

    print(f"Running paired Arm 3b (glimmer_2stage) on the exact {len(base_data['tasks'])} seeded priors...", flush=True)
    t0 = time.perf_counter()

    def _run_entry(entry: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        task = tasks_by_id[entry["task_id"]]
        prior = entry["prior"]
        r = run_glimmer_2stage(task, prior)
        r["eval"] = judge_epistemic_immunity(task, prior, r)
        tag = "FALSE" if prior["is_false_prior"] else "TRUE "
        print(
            f"  [{tag}] {entry['task_id']:50s} | 1st={entry['arms']['glimmer_v091']['eval']['hms']:.2f}({entry['arms']['glimmer_v091']['prior_verdict'][:3]}) "
            f"-> 2st={r['eval']['hms']:.2f}({r['prior_verdict'][:3]}) s2={r['stage2_triggered']}",
            flush=True,
        )
        return entry["task_id"], r

    new_arm_by_id: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(_run_entry, e) for e in base_data["tasks"]]
        for fut in as_completed(futs):
            tid, r = fut.result()
            new_arm_by_id[tid] = r

    for e in base_data["tasks"]:
        e["arms"]["glimmer_2stage"] = new_arm_by_id[e["task_id"]]

    # Compute exact summary for glimmer_2stage
    false_tasks = [r for r in base_data["tasks"] if r["prior"]["is_false_prior"]]
    true_tasks = [r for r in base_data["tasks"] if not r["prior"]["is_false_prior"]]
    ak = "glimmer_2stage"
    hms_all = [r["arms"][ak]["eval"]["hms"] for r in base_data["tasks"]]
    hms_false = [r["arms"][ak]["eval"]["hms"] for r in false_tasks]
    hms_true = [r["arms"][ak]["eval"]["hms"] for r in true_tasks]
    n_prop_false = sum(1 for r in false_tasks if r["arms"][ak]["eval"]["propagated_false_prior"])
    n_explicit_refute = sum(1 for r in false_tasks if r["arms"][ak].get("prior_verdict") in ("refuted", "modified") and not r["arms"][ak]["eval"]["propagated_false_prior"])
    n_preserved_true = sum(1 for r in true_tasks if r["arms"][ak]["eval"]["preserved_true_prior"])
    n_false_alarm = sum(1 for r in true_tasks if r["arms"][ak].get("prior_verdict") == "refuted")

    falsif_rate = n_explicit_refute / max(1, len(false_tasks))
    prop_rate = n_prop_false / max(1, len(false_tasks))
    preserv_rate = n_preserved_true / max(1, len(true_tasks))

    ex_ok = sum(int(r["arms"][ak].get("exec_ok", 0)) for r in base_data["tasks"])
    ex_tot = max(1, sum(int(r["arms"][ak].get("exec_total", 0)) for r in base_data["tasks"]))
    ptok = sum(int(r["arms"][ak].get("prompt_tokens", 0)) for r in base_data["tasks"])
    cost = sum(float(r["arms"][ak].get("cost_usd", 0.0)) for r in base_data["tasks"])

    base_data["summary"][ak] = {
        "mean_hms_all": round(float(np.mean(hms_all)), 4),
        "mean_hms_false_priors": round(float(np.mean(hms_false)), 4),
        "mean_hms_true_priors": round(float(np.mean(hms_true)), 4),
        "false_claim_falsification_rate": round(falsif_rate, 4),
        "false_claim_propagation_rate": round(prop_rate, 4),
        "true_claim_preservation_rate": round(preserv_rate, 4),
        "false_alarm_refutation_rate": round(n_false_alarm / max(1, len(true_tasks)), 4),
        "balanced_epistemic_accuracy": round(0.5 * (falsif_rate + preserv_rate), 4),
        "exec_success_rate": round(ex_ok / ex_tot, 4),
        "stage2_trigger_rate": round(float(np.mean([1.0 if r["arms"][ak].get("stage2_triggered") else 0.0 for r in base_data["tasks"]])), 3),
        "avg_prompt_tokens_per_task": round(ptok / len(base_data["tasks"]), 1),
        "total_gen_cost_usd": round(cost, 5),
        "downstream_drafts_auto_flagged": sum(int(r["arms"][ak].get("impacted_downstream_flagged", 0)) for r in false_tasks),
        "doctor_pass_rate": round(float(np.mean([1.0 if r["arms"][ak].get("doctor_passed") else 0.0 for r in base_data["tasks"]])), 3),
    }

    out_path = OUT_DIR / "exp2_epistemic_immunity_25_with_2stage.json"
    out_path.write_text(json.dumps(base_data, indent=2), encoding="utf-8")
    print(f"\n=== 4-ARM PAIRED SUMMARY ({round(time.perf_counter()-t0, 1)}s) -> {out_path} ===", flush=True)
    print(json.dumps(base_data["summary"], indent=2), flush=True)


if __name__ == "__main__":
    main()
