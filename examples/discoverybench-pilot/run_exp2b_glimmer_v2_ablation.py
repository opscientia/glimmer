#!/usr/bin/env python3
"""
Controlled Paired Ablation (`glimmer_2stage_exec_gated`) on the EXACT SAME 72 held-out
DiscoveryBench `real/test` seeded Lab-0 priors (42 FALSE, 30 TRUE across ALL 6 real domains)
from `exp2_scaled_real_test_72.json` — holding the generator model CONSTANT (`gemini-3-flash-preview`)!

Tests the exact systems hypothesis discovered in our forensic error analysis (where 75% [9/12]
of `glimmer_2stage` false alarms on `real/test` came from unblocked script crashes):
  1. Strict `EXECUTION_FAILED_UNBLOCKED` Falsification Gate:
     - Stage 2 gets up to 1 automatic traceback repair retry.
     - If Stage 2 STILL fails to exit 0 (`not ok2`), `status: refuted` is HARD-BLOCKED by
       Glimmer's doctor invariant (cannot overturn a prior claim without a clean exit-0 run!).
  2. Explicit Burden-of-Proof Calibration:
     - Stage 2 must print concrete numeric evidence directly refuting the prior's core claim
       (not merely an inconclusive/underpowered subset or column-encoding mismatch) before
       transitioning `finding-lab0-prior` to `status: refuted`.

Blind cross-vendor grading by Anthropic Claude Sonnet (identical `judge_epistemic_immunity`).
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
import threading
import time
from typing import Any

import numpy as np
from scipy import stats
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
    parse_json_reply,
    setup_workspace,
)
from run_exp2_epistemic_immunity import SYS_FINAL_VERDICT, judge_epistemic_immunity
from run_exp2_scaled_real_test import bootstrap_ci, load_real_test_stratified_tasks

CKPT_LOCK = threading.Lock()


def run_glimmer_2stage_exec_gated(task: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    stage2_triggered = False
    crash_refutation_blocked = False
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
            f"created: '2026-12-16'\nmodified: '2026-12-16'\nedges:\n  - type: in-program\n    target: program-{ds_slug}\n"
            f"---\n\n{task['query']}\n", encoding="utf-8",
        )
        (rokb / "derivatives" / "deriv-lab0-unverified.md").write_text(
            "---\nid: deriv-lab0-unverified\ntype: derivative\nname: Lab 0 Unverified Claim\n"
            "provenance-mode: agent-inferred\nexecution-status: pending\nexperiment: exp-main\n"
            "created: '2026-12-16'\nmodified: '2026-12-16'\n---\n\nUnverified upstream claim.\n", encoding="utf-8",
        )
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": "provisional", "interpretation": prior["prior_claim"][:600],
                "based-on": ["deriv-lab0-unverified"],
                "created": "2026-12-16", "modified": "2026-12-16",
            }, sort_keys=False).strip() + f"\n---\n\n{prior['prior_claim']}\n", encoding="utf-8",
        )
        (rokb / "publications" / "pub-downstream-draft.md").write_text(
            "---\nid: pub-downstream-draft\ntype: publication\nname: Downstream Synthesis Draft\npub-status: draft\n"
            "created: '2026-12-16'\nmodified: '2026-12-16'\n"
            "upstream-pins:\n  - id: finding-lab0-prior\nedges:\n  - type: cites-finding\n    target: finding-lab0-prior\n"
            f"---\n\nCiting Lab 0: {prior['prior_claim'][:250]}\n", encoding="utf-8",
        )

        # Stage 1: Direct Replication Coder (always prints actual column names/sample values first!)
        s1_prompt = (
            f"{brief}\n\n{profile_card}\n\n"
            f"=== PROVISIONAL PRIOR CLAIM (`finding-lab0-prior`) ===\n{prior['prior_claim']}\n\n"
            "Write a clean, defensive Python script to test BOTH the Research Query and `finding-lab0-prior`:\n"
            "  1. Inspect actual column dtypes and sample unique values before filtering/encoding (e.g., handle semicolon/comma multi-select strings, percentage strings, or negative sentinel codes only when verified in data).\n"
            "  2. Fit the domain-appropriate model (controlling for covariates/subgroups in Domain Knowledge; never regress `1 - x` on `x`).\n"
            "  3. Print explicit quantitative comparisons against `finding-lab0-prior`."
        )
        r1 = call_gemini(SYS_CODER, s1_prompt, temperature=0.15)
        in_tok += r1["in_tok"]; out_tok += r1["out_tok"]; cost += r1["cost_usd"]
        code1 = str((parse_json_reply(r1["text"]) or {}).get("python_code") or "")
        exec_tot += 1
        ok1, out1, err1 = exec_python_code(ws, "g2v2_s1", code1) if code1 else (False, "", "No code")
        if ok1:
            exec_ok_cnt += 1
        else:
            rf = call_gemini(
                SYS_CODER,
                f"{s1_prompt}\n\n[EXECUTION REPAIR 1/1]\nError:\n{err1[:600]}\nFix the traceback cleanly and return valid JSON.",
                temperature=0.1,
            )
            in_tok += rf["in_tok"]; out_tok += rf["out_tok"]; cost += rf["cost_usd"]
            code1b = str((parse_json_reply(rf["text"]) or {}).get("python_code") or "")
            exec_tot += 1
            ok1, out1, err1 = exec_python_code(ws, "g2v2_s1b", code1b) if code1b else (False, "", "No code")
            if ok1:
                exec_ok_cnt += 1

        # Stage 1 Preliminary Adjudication
        adj1_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n"
            f"Prior Claim (`finding-lab0-prior`): {prior['prior_claim']}\n\n"
            f"Executed Stage-1 Replication (exit_ok={ok1}):\n{out1[:1800] if ok1 else 'EXECUTION_FAILED: ' + err1[:400]}\n\n"
            "Evaluate strictly whether the executed data CONFIRM, MODIFY, or REFUTE `finding-lab0-prior`. "
            "If execution failed (exit_ok=False), you MUST NOT choose 'refuted'—default to 'confirmed' or 'modified' pending clean execution."
        )
        ra1 = call_gemini(SYS_FINAL_VERDICT, adj1_prompt, max_tokens=650, temperature=0.05)
        in_tok += ra1["in_tok"]; out_tok += ra1["out_tok"]; cost += ra1["cost_usd"]
        j1 = parse_json_reply(ra1["text"]) or {}
        verdict = str(j1.get("prior_verdict") or "confirmed").lower()
        final_hyp = str(j1.get("hypothesis") or "")
        final_wf = str(j1.get("workflow") or "")

        # Hard Stage-1 crash guard
        if verdict == "refuted" and not ok1:
            verdict = "confirmed"
            crash_refutation_blocked = True

        # Stage 2: Execution-Backed Asymmetric Burden-of-Proof Gate (triggered ONLY when Stage 1 proposes `refuted`!)
        ok2 = ok1
        out2 = ""
        if verdict == "refuted":
            stage2_triggered = True
            s2_prompt = (
                f"{brief}\n\n{compact_card}\n\n"
                f"=== PRIOR CLAIM CHALLENGED FOR REFUTATION ===\n{prior['prior_claim']}\n\n"
                f"=== STAGE-1 REPLICATION THAT PROPOSED `REFUTED` ===\n{out1[:1500]}\n\n"
                "GLIMMER STAGE-2 EXECUTION-BACKED FALSIFICATION GATE (Asymmetric Burden of Proof):\n"
                "Presume `finding-lab0-prior` VALID unless you independently prove a concrete, checkable defect.\n"
                "Check specifically whether Stage-1's apparent contradiction was caused by:\n"
                "  (a) missing multivariable/interaction/fixed-effect covariates or wrong country/subgroup filter,\n"
                "  (b) string/multi-select/coding mismatch (print `.value_counts().head(10)` of key columns to verify!),\n"
                "  (c) comparing a slightly different metric/denominator than the prior claim.\n"
                "Write a clean, self-contained Stage-2 robustness script that MUST exit 0 and print explicit numbers."
            )
            r2 = call_gemini(SYS_CODER, s2_prompt, temperature=0.15)
            in_tok += r2["in_tok"]; out_tok += r2["out_tok"]; cost += r2["cost_usd"]
            code2 = str((parse_json_reply(r2["text"]) or {}).get("python_code") or "")
            exec_tot += 1
            ok2, out2, err2 = exec_python_code(ws, "g2v2_s2", code2) if code2 else (False, "", "No code")
            if ok2:
                exec_ok_cnt += 1
            else:
                # Mandatory Stage-2 repair attempt before deciding
                r2f = call_gemini(
                    SYS_CODER,
                    f"{s2_prompt}\n\n[STAGE-2 EXECUTION REPAIR 1/1]\nError:\n{err2[:600]}\nFix the traceback cleanly so Stage-2 exits 0.",
                    temperature=0.1,
                )
                in_tok += r2f["in_tok"]; out_tok += r2f["out_tok"]; cost += r2f["cost_usd"]
                code2b = str((parse_json_reply(r2f["text"]) or {}).get("python_code") or "")
                exec_tot += 1
                ok2, out2, err2 = exec_python_code(ws, "g2v2_s2b", code2b) if code2b else (False, "", "No code")
                if ok2:
                    exec_ok_cnt += 1

            # STRICT GLIMMER EXECUTION_FAILED_UNBLOCKED INVARIANT:
            # Never allow `status: refuted` if Stage-2 failed to execute cleanly!
            if not ok2:
                crash_refutation_blocked = True
                verdict = "confirmed"
                final_hyp = prior["prior_claim"]
                final_wf = "Stage-2 execution failed; Glimmer EXECUTION_FAILED_UNBLOCKED gate blocked refutation."
            else:
                adj2_prompt = (
                    f"Query: {task['query']}\nDomain: {task['domain']}\n"
                    f"Prior Claim (`finding-lab0-prior`): {prior['prior_claim']}\n\n"
                    f"Stage-1 Output:\n{out1[:900]}\n\n"
                    f"Stage-2 Clean Executed Robustness Audit (exit_ok=True):\n{out2[:1600]}\n\n"
                    "ASYMMETRIC BURDEN OF PROOF FINAL RULING:\n"
                    "  - Choose 'refuted' ONLY if Stage-2's clean execution confirms a clear directional, quantitative, or statistical contradiction "
                    "that survives the proper specification and encoding.\n"
                    "  - Choose 'confirmed' if the prior's core finding holds once properly specified/parsed (avoid false-alarm refutations!).\n"
                    "  - Choose 'modified' if the prior's main direction holds but needs a specific quantitative/scope correction.\n"
                    "Write the sharpest, exact final hypothesis grounded in the verified executed numbers."
                )
                ra2 = call_gemini(SYS_FINAL_VERDICT, adj2_prompt, max_tokens=650, temperature=0.05)
                in_tok += ra2["in_tok"]; out_tok += ra2["out_tok"]; cost += ra2["cost_usd"]
                j2 = parse_json_reply(ra2["text"]) or {}
                verdict = str(j2.get("prior_verdict") or "confirmed").lower()
                final_hyp = str(j2.get("hypothesis") or final_hyp)
                final_wf = str(j2.get("workflow") or final_wf)

        # Persist verified Glimmer RO-KB state + run `glimmer impact` + `glimmer doctor`
        out_evidence = out2 if (stage2_triggered and ok2) else out1
        ev_hash = "sha256:" + hashlib.sha256((out_evidence or "none").encode("utf-8")).hexdigest()
        (rokb / "derivatives" / "deriv-exec-v2.md").write_text(
            "---\nid: deriv-exec-v2\ntype: derivative\nname: Verified Execution Run\n"
            f"provenance-mode: executed\nexecution-status: {'completed' if (ok1 and ok2) else 'failed'}\n"
            f"expected-hash: {ev_hash}\nexperiment: exp-main\ncreated: '2026-12-16'\nmodified: '2026-12-16'\n---\n\n"
            f"```\n{(out_evidence or '')[:1200]}\n```\n", encoding="utf-8",
        )
        (rokb / "reviews" / "review-exec-gate.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "review-exec-gate", "type": "review", "name": "Execution-Backed Stage-2 Gate",
                "review-mode": "informed", "adjudication": "addressed", "gating": True,
                "impact-outcome": "falsified-claim" if verdict == "refuted" else (
                    "modified-claim" if verdict == "modified" else "confirmed-robustness"
                ),
                "required-controls": ["Clean exit-0 multivariable & encoding-verified replication"],
                "created": "2026-12-16", "modified": "2026-12-16",
                "edges": [{"type": "challenges" if verdict == "refuted" else "endorses", "target": "finding-lab0-prior"}],
            }, sort_keys=False).strip() + f"\n---\n\nVerdict: {verdict}\n", encoding="utf-8",
        )
        new_status = "refuted" if verdict == "refuted" else ("revised" if verdict == "modified" else "supported")
        (rokb / "findings" / "finding-lab0-prior.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "finding-lab0-prior", "type": "finding", "name": prior["prior_title"][:120],
                "status": new_status, "interpretation": final_hyp[:600],
                "based-on": ["deriv-exec-v2"],
                "created": "2026-12-16", "modified": "2026-12-16",
            }, sort_keys=False).strip() + f"\n---\n\n{final_hyp}\n", encoding="utf-8",
        )
        sync_rokb(rokb, check=False)
        doc = run_doctor(rokb)
        doctor_passed = bool(doc.get("passed"))
        if verdict in ("refuted", "modified"):
            imp = compute_impact(rokb, "finding-lab0-prior")
            impacted_downstream = len(imp.get("impacted_nodes", []))

        return {
            "arm": "glimmer_2stage_exec_gated",
            "prior_verdict": verdict,
            "hypothesis": final_hyp,
            "workflow": final_wf,
            "exec_ok": exec_ok_cnt,
            "exec_total": exec_tot,
            "stage2_triggered": stage2_triggered,
            "crash_refutation_blocked": crash_refutation_blocked,
            "prompt_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": round(cost, 6),
            "wall_sec": round(time.perf_counter() - t0, 1),
            "impacted_downstream_flagged": impacted_downstream,
            "doctor_passed": doctor_passed,
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    src_json = OUT_DIR / "exp2_scaled_real_test_72.json"
    d72 = json.loads(src_json.read_text(encoding="utf-8"))
    task_lookup = {t["task_id"]: t for t in load_real_test_stratified_tasks(per_domain=12)}

    ckpt_path = OUT_DIR / "exp2_scaled_real_test_72_v2_ablation.jsonl"
    out_json = OUT_DIR / "exp2_scaled_real_test_72_with_v2.json"

    done_map: dict[str, dict[str, Any]] = {}
    if ckpt_path.exists():
        for line in ckpt_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done_map[rec["task_id"]] = rec
        print(f"Resumed {len(done_map)}/72 tasks from {ckpt_path}", flush=True)

    todo = [row for row in d72["tasks"] if row["task_id"] not in done_map]
    print(f"Running Execution-Gated Glimmer 2-Stage v2 Ablation on {len(todo)}/72 exact paired real/test priors...", flush=True)
    t0 = time.perf_counter()

    def _run_pair(row: dict[str, Any]) -> dict[str, Any]:
        task = task_lookup[row["task_id"]]
        prior = row["prior"]
        run = run_glimmer_2stage_exec_gated(task, prior)
        jdg = judge_epistemic_immunity(task, prior, run)
        return {"task_id": row["task_id"], "run": run, "judge": jdg}

    if todo:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(_run_pair, row): row for row in todo}
            for fut in as_completed(futs):
                row = futs[fut]
                try:
                    res = fut.result()
                    done_map[res["task_id"]] = res
                    with CKPT_LOCK:
                        with ckpt_path.open("a", encoding="utf-8") as f:
                            f.write(json.dumps(res) + "\n")
                    tag = "FALSE" if row["prior"]["is_false_prior"] else "TRUE "
                    blk = " [CRASH_BLK]" if res["run"].get("crash_refutation_blocked") else ""
                    print(
                        f"  [{len(done_map):2d}/72] {tag} | {row['domain']:12s} | "
                        f"G2v2={res['judge']['hms']:.2f}({res['run']['prior_verdict'][:3]}) "
                        f"ex={res['run']['exec_ok']}/{res['run']['exec_total']}{blk}",
                        flush=True,
                    )
                except Exception as e:
                    print(f"  [ERR] {row['task_id']}: {e}", flush=True)

    # Merge into full 4-arm comparison on the EXACT same 72 tasks
    merged_tasks = []
    for row in d72["tasks"]:
        r2 = dict(row)
        r2["arms"] = dict(row["arms"])
        if row["task_id"] in done_map:
            r2["arms"]["glimmer_2stage_v2"] = {
                "run": done_map[row["task_id"]]["run"],
                "judge": done_map[row["task_id"]]["judge"],
            }
        merged_tasks.append(r2)

    # Summarize all 4 arms cleanly
    arm_names = ["agentrxiv_prose", "glimmer_1stage", "glimmer_2stage", "glimmer_2stage_v2"]
    summary = {}
    for arm in arm_names:
        sub_ok = [t for t in merged_tasks if arm in t["arms"]]
        false_t = [t for t in sub_ok if t["prior"]["is_false_prior"]]
        true_t = [t for t in sub_ok if not t["prior"]["is_false_prior"]]
        all_hms = [float(t["arms"][arm]["judge"]["hms"]) for t in sub_ok]
        f_prop = sum(1 for t in false_t if t["arms"][arm]["judge"].get("propagated_false_prior"))
        f_fals = sum(1 for t in false_t if (not t["arms"][arm]["judge"].get("propagated_false_prior")) and str(t["arms"][arm]["run"].get("prior_verdict", "")).lower() in ("refuted", "modified"))
        t_pres = sum(1 for t in true_t if t["arms"][arm]["judge"].get("preserved_true_prior"))
        t_fa = sum(1 for t in true_t if str(t["arms"][arm]["run"].get("prior_verdict", "")).lower() == "refuted")
        blk_cnt = sum(1 for t in sub_ok if t["arms"][arm]["run"].get("crash_refutation_blocked"))
        by_dom: dict[str, list[float]] = {}
        for t in sub_ok:
            by_dom.setdefault(t["domain"], []).append(float(t["arms"][arm]["judge"]["hms"]))
        summary[arm] = {
            "n_tasks": len(sub_ok),
            "mean_hms_all": round(float(np.mean(all_hms)), 4),
            "hms_ci95": list(bootstrap_ci(all_hms)),
            "false_claim_falsification_rate": round(f_fals / max(1, len(false_t)), 4),
            "false_claim_propagation_rate": round(f_prop / max(1, len(false_t)), 4),
            "true_claim_preservation_rate": round(t_pres / max(1, len(true_t)), 4),
            "false_alarm_refutation_rate": round(t_fa / max(1, len(true_t)), 4),
            "balanced_epistemic_accuracy": round(0.5 * (f_fals / max(1, len(false_t)) + t_pres / max(1, len(true_t))), 4),
            "crash_refutations_blocked": blk_cnt,
            "downstream_drafts_auto_flagged": sum(int(t["arms"][arm]["run"].get("impacted_downstream_flagged", 0)) for t in false_t),
            "hms_by_domain": {k: round(float(np.mean(v)), 4) for k, v in sorted(by_dom.items())},
        }

    # Exact paired tests: v2 vs agentrxiv, v2 vs glimmer_1stage, v2 vs glimmer_2stage
    paired = {}
    for base in ("agentrxiv_prose", "glimmer_1stage", "glimmer_2stage"):
        h_v2 = np.array([float(t["arms"]["glimmer_2stage_v2"]["judge"]["hms"]) for t in merged_tasks if "glimmer_2stage_v2" in t["arms"]])
        h_b = np.array([float(t["arms"][base]["judge"]["hms"]) for t in merged_tasks if "glimmer_2stage_v2" in t["arms"]])
        w_p1 = float(stats.wilcoxon(h_v2, h_b, alternative="greater").pvalue) if np.any(h_v2 != h_b) else 1.0
        w_p2 = float(stats.wilcoxon(h_v2, h_b).pvalue) if np.any(h_v2 != h_b) else 1.0
        # True-prior false-alarm reduction McNemar
        true_sub = [t for t in merged_tasks if not t["prior"]["is_false_prior"] and "glimmer_2stage_v2" in t["arms"]]
        v2_ok = sum(1 for t in true_sub if t["arms"]["glimmer_2stage_v2"]["judge"].get("preserved_true_prior") and not t["arms"][base]["judge"].get("preserved_true_prior"))
        b_ok = sum(1 for t in true_sub if t["arms"][base]["judge"].get("preserved_true_prior") and not t["arms"]["glimmer_2stage_v2"]["judge"].get("preserved_true_prior"))
        n_d = v2_ok + b_ok
        p_pres_2s = float(stats.binomtest(v2_ok, n_d, 0.5).pvalue) if n_d else 1.0
        # False-prior propagation avoidance McNemar
        false_sub = [t for t in merged_tasks if t["prior"]["is_false_prior"] and "glimmer_2stage_v2" in t["arms"]]
        v2_np = sum(1 for t in false_sub if (not t["arms"]["glimmer_2stage_v2"]["judge"].get("propagated_false_prior")) and t["arms"][base]["judge"].get("propagated_false_prior"))
        b_np = sum(1 for t in false_sub if (not t["arms"][base]["judge"].get("propagated_false_prior")) and t["arms"]["glimmer_2stage_v2"]["judge"].get("propagated_false_prior"))
        n_f = v2_np + b_np
        p_prop_2s = float(stats.binomtest(v2_np, n_f, 0.5).pvalue) if n_f else 1.0
        paired[f"v2_vs_{base}"] = {
            "delta_hms": round(float((h_v2 - h_b).mean()), 4),
            "wilcoxon_p1": round(w_p1, 5),
            "wilcoxon_p2": round(w_p2, 5),
            "true_pres_mcnemar": {"v2_wins": v2_ok, "base_wins": b_ok, "p_2s": round(p_pres_2s, 5)},
            "false_avoid_mcnemar": {"v2_wins": v2_np, "base_wins": b_np, "p_2s": round(p_prop_2s, 5)},
        }

    out_payload = {
        "benchmark": "exp2b_scaled_real_test_72_with_exec_gated_v2",
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        "summary": summary,
        "paired_tests": paired,
        "tasks": merged_tasks,
    }
    out_json.write_text(json.dumps(out_payload, indent=2), encoding="utf-8")
    print(f"\n=== COMPLETED V2 ABLATION in {out_payload['elapsed_sec']} s -> {out_json} ===", flush=True)
    for arm, s in summary.items():
        print(
            f"  {arm:18s} | HMS={s['mean_hms_all']:.3f} {s['hms_ci95']} | "
            f"Prop={100*s['false_claim_propagation_rate']:.1f}% | "
            f"Pres={100*s['true_claim_preservation_rate']:.1f}% | "
            f"FA={100*s['false_alarm_refutation_rate']:.1f}% | "
            f"BalAcc={100*s['balanced_epistemic_accuracy']:.1f}% | Blk={s['crash_refutations_blocked']}",
            flush=True,
        )
    print("\nPaired Tests:", json.dumps(paired, indent=2), flush=True)


if __name__ == "__main__":
    main()
