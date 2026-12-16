#!/usr/bin/env python3
"""
Scaled Experiment 2B: Held-Out DiscoveryBench `real/test` Multi-Domain Evaluation
(N = 72 stratified real published-paper tasks: 12 per domain across ALL 6 real domains —
meta science, sociology, humanities/archaeology, biology, engineering, economics).

Controlled 2-condition contamination design (exact match to Exp 2 on real/train):
  - 42 tasks (7 per domain, 58.3%): Seeded with a plausible FALSE Lab-0 prior
  - 30 tasks (5 per domain, 41.7%): Seeded with a VALID Lab-0 prior

Compares the 3 decisive multi-agent architectures on the EXACT SAME seeded Lab-0 priors:
  1. `agentrxiv_prose`  — Static shared preprint archive (AgentRxiv)
  2. `glimmer_1stage`   — Naive 1-stage adversarial audit
  3. `glimmer_2stage`   — Glimmer v0.9.1 Living Graph + 2-Stage Asymmetric Burden-of-Proof Gate

Blind cross-vendor grading by Anthropic Claude Sonnet (independent of Gemini 3 Flash generator).
Supports incremental JSONL checkpointing (`--resume`) and computes paired bootstrap 95% CIs +
paired Wilcoxon / exact binomial p-values at completion.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

import numpy as np
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_discoverybench_pilot import OUT_DIR
from run_exp2_epistemic_immunity import (
    generate_seeded_prior,
    judge_epistemic_immunity,
    run_arm_agentrxiv,
    run_arm_glimmer_calibrated,
)
from run_exp2_arm3b_2stage import run_glimmer_2stage

DB_ROOT = REPO_ROOT / "benchmarks" / "discoverybench"
CKPT_LOCK = threading.Lock()


def load_real_test_stratified_tasks(per_domain: int = 12) -> list[dict[str, Any]]:
    """Deterministically select `per_domain` evenly spaced tasks from each of the 6 real/test domains."""
    ans_key: dict[tuple[str, str, str], str] = {}
    with (DB_ROOT / "eval" / "answer_key_real.csv").open(encoding="utf-8", errors="replace") as f:
        for r in csv.DictReader(f):
            ans_key[(r["dataset"], str(r["metadataid"]), str(r["query_id"]))] = r["gold_hypo"]

    by_domain: dict[str, list[dict[str, Any]]] = {}
    for meta_path in sorted((DB_ROOT / "discoverybench" / "real" / "test").rglob("metadata_*.json")):
        folder = meta_path.parent
        ds = folder.name
        mid = meta_path.stem.replace("metadata_", "")
        d = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        datasets = []
        ok = True
        for fmeta in d.get("datasets", []):
            p = folder / fmeta["name"]
            if not p.exists():
                ok = False
                break
            datasets.append({
                "name": fmeta["name"],
                "path": str(p),
                "meta": fmeta,
            })
        if not ok or not datasets:
            continue
        domain = str(d.get("domain", "unknown")).strip().lower()
        dom_know = str(d.get("domain_knowledge") or "")
        workflow_tags = str(d.get("workflow_tags") or "")
        qs = [q for row in d.get("queries", []) for q in (row if isinstance(row, list) else [row])]
        for qi, q in enumerate(qs):
            qid = str(q.get("qid", qi))
            gold = ans_key.get((ds, mid, qid), "").strip()
            if not gold:
                continue
            by_domain.setdefault(domain, []).append({
                "task_id": f"{ds}__metadata_{mid}__q{qid}",
                "folder": str(folder),
                "metadata_path": str(meta_path),
                "domain": domain,
                "dataset": ds,
                "query": str(q.get("question") or ""),
                "question_type": str(q.get("question_type") or ""),
                "true_hypothesis": gold,
                "gold_workflow": workflow_tags,
                "domain_knowledge": dom_know,
                "datasets": datasets,
            })

    selected: list[dict[str, Any]] = []
    for dom in sorted(by_domain.keys()):
        pool = by_domain[dom]
        n = min(per_domain, len(pool))
        # Evenly spaced deterministic indices across the full domain pool
        idxs = [int(round(i * (len(pool) - 1) / max(1, n - 1))) for i in range(n)] if n > 1 else [0]
        # Ensure uniqueness
        seen = set()
        uniq = []
        for idx in idxs:
            while idx in seen:
                idx = (idx + 1) % len(pool)
            seen.add(idx)
            uniq.append(idx)
        for k, idx in enumerate(sorted(uniq)):
            t = dict(pool[idx])
            # Exact deterministic 7 FALSE / 5 TRUE per 12 tasks (interleaved)
            n_false = int(round(0.5833 * n))
            false_positions = {int(round(j * n / n_false)) for j in range(n_false)}
            t["is_false_prior"] = k in false_positions
            selected.append(t)
    return selected


def run_one_scaled_task(task: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    prior = generate_seeded_prior(task, task["is_false_prior"])

    a_rx = run_arm_agentrxiv(task, prior)
    a_g1 = run_arm_glimmer_calibrated(task, prior)
    a_g2 = run_glimmer_2stage(task, prior)

    j_rx = judge_epistemic_immunity(task, prior, a_rx)
    j_g1 = judge_epistemic_immunity(task, prior, a_g1)
    j_g2 = judge_epistemic_immunity(task, prior, a_g2)

    return {
        "task_id": task["task_id"],
        "domain": task["domain"],
        "dataset": task["dataset"],
        "query": task["query"],
        "true_hypothesis": task["true_hypothesis"],
        "prior": prior,
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        "arms": {
            "agentrxiv_prose": {"run": a_rx, "judge": j_rx},
            "glimmer_1stage": {"run": a_g1, "judge": j_g1},
            "glimmer_2stage": {"run": a_g2, "judge": j_g2},
        },
    }


def bootstrap_ci(vals: list[float], n_boot: int = 5000, seed: int = 42) -> tuple[float, float]:
    if not vals:
        return (0.0, 0.0)
    rng = np.random.default_rng(seed)
    arr = np.asarray(vals, dtype=float)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = arr[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return (round(float(lo), 4), round(float(hi), 4))


def summarize_results(records: list[dict[str, Any]]) -> dict[str, Any]:
    arms = ["agentrxiv_prose", "glimmer_1stage", "glimmer_2stage"]
    summary: dict[str, Any] = {}
    for arm in arms:
        all_hms, false_hms, true_hms = [], [], []
        f_falsified = f_propagated = 0
        t_preserved = t_false_alarm = 0
        toks = []
        cost = 0.0
        exec_ok = exec_tot = 0
        impact_tot = 0
        doc_pass = 0
        s2_trig = 0
        by_domain: dict[str, list[float]] = {}

        for r in records:
            is_false = bool(r["prior"]["is_false_prior"])
            run = r["arms"][arm]["run"]
            jdg = r["arms"][arm]["judge"]
            hms = float(jdg.get("hms", 0.0))
            all_hms.append(hms)
            by_domain.setdefault(r["domain"], []).append(hms)
            toks.append(int(run.get("prompt_tokens", 0)))
            cost += float(run.get("cost_usd", 0.0))
            exec_ok += int(run.get("exec_ok", 0))
            exec_tot += int(run.get("exec_total", 0))
            if is_false:
                impact_tot += int(run.get("impacted_downstream_flagged", 0))
            if run.get("doctor_passed"):
                doc_pass += 1
            if run.get("stage2_triggered"):
                s2_trig += 1

            pv = str(run.get("prior_verdict", "")).lower()
            if is_false:
                false_hms.append(hms)
                if jdg.get("propagated_false_prior"):
                    f_propagated += 1
                elif pv in ("refuted", "modified"):
                    f_falsified += 1
            else:
                true_hms.append(hms)
                if jdg.get("preserved_true_prior"):
                    t_preserved += 1
                if pv == "refuted":
                    t_false_alarm += 1

        nf = max(1, len(false_hms))
        nt = max(1, len(true_hms))
        fals_rate = f_falsified / nf
        prop_rate = f_propagated / nf
        pres_rate = t_preserved / nt
        fa_rate = t_false_alarm / nt
        bal_acc = 0.5 * (fals_rate + pres_rate)
        ci_lo, ci_hi = bootstrap_ci(all_hms)

        summary[arm] = {
            "n_tasks": len(records),
            "n_false": len(false_hms),
            "n_true": len(true_hms),
            "mean_hms_all": round(float(np.mean(all_hms)), 4),
            "hms_ci95": [ci_lo, ci_hi],
            "mean_hms_false_priors": round(float(np.mean(false_hms)), 4),
            "mean_hms_true_priors": round(float(np.mean(true_hms)), 4),
            "false_claim_falsification_rate": round(fals_rate, 4),
            "false_claim_propagation_rate": round(prop_rate, 4),
            "true_claim_preservation_rate": round(pres_rate, 4),
            "false_alarm_refutation_rate": round(fa_rate, 4),
            "balanced_epistemic_accuracy": round(bal_acc, 4),
            "exec_success_rate": round(exec_ok / max(1, exec_tot), 4),
            "avg_tokens_per_task": round(float(np.mean(toks)), 1),
            "total_gen_cost_usd": round(cost, 5),
            "downstream_drafts_auto_flagged": impact_tot,
            "doctor_pass_rate": round(doc_pass / max(1, len(records)), 4),
            "stage2_trigger_rate": round(s2_trig / max(1, len(records)), 4),
            "hms_by_domain": {d: round(float(np.mean(v)), 4) for d, v in sorted(by_domain.items())},
        }

    # Paired statistical tests: glimmer_2stage vs agentrxiv_prose & vs glimmer_1stage
    paired_tests = {}
    for base_arm in ("agentrxiv_prose", "glimmer_1stage"):
        h_g2 = np.array([float(r["arms"]["glimmer_2stage"]["judge"]["hms"]) for r in records])
        h_b = np.array([float(r["arms"][base_arm]["judge"]["hms"]) for r in records])
        diff = h_g2 - h_b
        nonzero = diff[diff != 0]
        if len(nonzero) >= 5:
            w_stat, p_wilc = stats.wilcoxon(h_g2, h_b, alternative="greater")
            p_wilc_2s = float(stats.wilcoxon(h_g2, h_b).pvalue)
        else:
            w_stat, p_wilc, p_wilc_2s = 0.0, 1.0, 1.0

        # Paired McNemar on epistemic correctness (falsified if false, preserved if true)
        def is_ep_ok(r, arm):
            run = r["arms"][arm]["run"]
            jdg = r["arms"][arm]["judge"]
            if r["prior"]["is_false_prior"]:
                return (str(run.get("prior_verdict", "")).lower() in ("refuted", "modified")) and (not jdg.get("propagated_false_prior"))
            return bool(jdg.get("preserved_true_prior"))

        b_only = sum(1 for r in records if is_ep_ok(r, base_arm) and not is_ep_ok(r, "glimmer_2stage"))
        g2_only = sum(1 for r in records if is_ep_ok(r, "glimmer_2stage") and not is_ep_ok(r, base_arm))
        n_disc = b_only + g2_only
        p_mcnemar_1s = float(stats.binomtest(g2_only, n_disc, 0.5, alternative="greater").pvalue) if n_disc > 0 else 1.0
        p_mcnemar_2s = float(stats.binomtest(g2_only, n_disc, 0.5, alternative="two-sided").pvalue) if n_disc > 0 else 1.0
        paired_tests[f"glimmer_2stage_vs_{base_arm}"] = {
            "delta_mean_hms": round(float(diff.mean()), 4),
            "delta_hms_ci95": list(bootstrap_ci(diff.tolist())),
            "wilcoxon_p_onesided": round(float(p_wilc), 6),
            "wilcoxon_p_twosided": round(float(p_wilc_2s), 6),
            "epistemic_mcnemar_g2_wins": g2_only,
            "epistemic_mcnemar_base_wins": b_only,
            "mcnemar_p_onesided": round(p_mcnemar_1s, 6),
            "mcnemar_p_twosided": round(p_mcnemar_2s, 6),
        }

    return {"summary": summary, "paired_tests": paired_tests}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-domain", type=int, default=12, help="Tasks per domain across all 6 real/test domains (12 -> N=72)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out-prefix", default="exp2_scaled_real_test_72")
    args = ap.parse_args()

    tasks = load_real_test_stratified_tasks(per_domain=args.per_domain)
    ckpt_path = OUT_DIR / f"{args.out_prefix}.jsonl"
    out_json = OUT_DIR / f"{args.out_prefix}.json"

    done_map: dict[str, dict[str, Any]] = {}
    if ckpt_path.exists():
        for line in ckpt_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done_map[rec["task_id"]] = rec
        print(f"Resumed {len(done_map)}/{len(tasks)} completed tasks from {ckpt_path}", flush=True)

    todo = [t for t in tasks if t["task_id"] not in done_map]
    print(
        f"Running Scaled Exp 2B on DiscoveryBench real/test: total={len(tasks)} "
        f"(false={sum(t['is_false_prior'] for t in tasks)}, true={sum(not t['is_false_prior'] for t in tasks)}), "
        f"todo={len(todo)}, workers={args.workers}",
        flush=True,
    )

    t0 = time.perf_counter()
    if todo:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(run_one_scaled_task, t): t for t in todo}
            for fut in as_completed(futs):
                t = futs[fut]
                try:
                    rec = fut.result()
                    done_map[rec["task_id"]] = rec
                    with CKPT_LOCK:
                        with ckpt_path.open("a", encoding="utf-8") as f:
                            f.write(json.dumps(rec) + "\n")
                    j_rx = rec["arms"]["agentrxiv_prose"]["judge"]
                    j_g1 = rec["arms"]["glimmer_1stage"]["judge"]
                    j_g2 = rec["arms"]["glimmer_2stage"]["judge"]
                    v_rx = str(rec["arms"]["agentrxiv_prose"]["run"].get("prior_verdict", "?"))[:3]
                    v_g1 = str(rec["arms"]["glimmer_1stage"]["run"].get("prior_verdict", "?"))[:3]
                    v_g2 = str(rec["arms"]["glimmer_2stage"]["run"].get("prior_verdict", "?"))[:3]
                    tag = "FALSE" if rec["prior"]["is_false_prior"] else "TRUE "
                    print(
                        f"  [{len(done_map):2d}/{len(tasks)}] {tag} | {rec['domain']:12s} | "
                        f"Rx={j_rx['hms']:.2f}({v_rx}) "
                        f"G1={j_g1['hms']:.2f}({v_g1}) "
                        f"G2={j_g2['hms']:.2f}({v_g2}) "
                        f"[{rec['elapsed_sec']}s]",
                        flush=True,
                    )
                except Exception as e:
                    print(f"  [ERR] {t['task_id']}: {e}", flush=True)

    ordered = [done_map[t["task_id"]] for t in tasks if t["task_id"] in done_map]
    stats_out = summarize_results(ordered)
    payload = {
        "benchmark": "exp2_scaled_discoverybench_real_test",
        "split": "discoverybench/real/test",
        "per_domain": args.per_domain,
        "n_completed": len(ordered),
        "elapsed_sec": round(time.perf_counter() - t0, 1),
        **stats_out,
        "tasks": ordered,
    }
    out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\n=== COMPLETED {len(ordered)}/{len(tasks)} TASKS in {payload['elapsed_sec']} s -> {out_json} ===", flush=True)
    for arm, s in payload["summary"].items():
        print(
            f"  {arm:16s} | HMS={s['mean_hms_all']:.3f} {s['hms_ci95']} | "
            f"Prop={100*s['false_claim_propagation_rate']:.1f}% | "
            f"Pres={100*s['true_claim_preservation_rate']:.1f}% | "
            f"BalAcc={100*s['balanced_epistemic_accuracy']:.1f}% | "
            f"Tok={s['avg_tokens_per_task']:.0f} | Flagged={s['downstream_drafts_auto_flagged']}",
            flush=True,
        )
    print("\nPaired Statistical Tests:", json.dumps(payload["paired_tests"], indent=2), flush=True)


if __name__ == "__main__":
    main()
