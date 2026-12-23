#!/usr/bin/env python3
"""Exp 2C: does Glimmer verify claims better than a prose archive on FRESH tasks?

Diagnosis on the 72 Exp 2B tasks (now development data) found that the losses came from
  1. agents writing code without seeing any data values,
  2. scripts printing conclusions written before the results existed, and
  3. an adjudicator that called a claim false when only its exact figure differed.
This script freezes the fixes and tests them on the DiscoveryBench real/test tasks whose
gold answer appears nowhere in those 72.

FROZEN ANALYSIS (committed before the fresh tasks were run)
  Verdict:    supported / refuted / inconclusive. No LLM judge: verdicts are compared with the label.
  Primary:    balanced accuracy, inconclusive counted as wrong; glimmer minus archive_orig.
  Secondary:  glimmer minus archive_fixed (same tooling and rule: isolates the method),
              glimmer minus glimmer_old_rule (same evidence: isolates the rule),
              glimmer minus v2_published, and glimmer minus no_data.
  Intervals:  95% paired bootstrap, resampling gold answers (tasks sharing one are not independent).

    python run_exp2c_fresh_holdout.py priors
    python run_exp2c_fresh_holdout.py run --arm glimmer      # one process per arm, resumable
    python run_exp2c_fresh_holdout.py score
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_discoverybench_pilot as P
import run_exp2_epistemic_immunity as E2
from run_exp2_scaled_real_test import load_real_test_stratified_tasks

OUT = P.OUT_DIR / "exp2c_fresh"
PRIORS = OUT / "priors.json"
SANDBOX = Path(__file__).resolve().parent / "agent_code.sb"
SPEND = [0.0]
CAP_USD = float(os.environ.get("EXP2C_CAP_USD", "4"))
LOCK = threading.Lock()
EX = threading.Semaphore(int(os.environ.get("EXP2C_EXEC_SLOTS", "3")))


def call(system, user, *, max_tokens=1600, temperature=0.25):
    if SPEND[0] >= CAP_USD:
        raise RuntimeError(f"spend cap ${CAP_USD} reached")
    r = P.call_gemini(system, user, max_tokens=max_tokens, temperature=temperature)
    with LOCK:  # list price, higher than the rate used in the earlier experiments
        SPEND[0] += (r["in_tok"] * 0.5 + r["out_tok"] * 3.0) / 1e6
    return r


def run_code(ws, tag, code):
    """Run model-written code with no network, no writes outside `ws`, and no access to answers or credentials."""
    if not shutil.which("sandbox-exec"):
        raise RuntimeError("macOS sandbox-exec is required to run model-written code")
    ws = Path(os.path.realpath(ws))
    f = ws / f"run_{tag}.py"
    f.write_text(code, encoding="utf-8")
    env = {"HOME": ws, "TMPDIR": ws, "MPLCONFIGDIR": ws, "PATH": "/usr/bin:/bin", "OMP_NUM_THREADS": 1}
    if os.environ.get("DYLD_LIBRARY_PATH"):
        env["DYLD_LIBRARY_PATH"] = os.environ["DYLD_LIBRARY_PATH"]
    cmd = ["/usr/bin/sandbox-exec", "-D", f"WS={ws}", "-D", f"HOME_DIR={Path.home()}",
           "-D", f"ANSWERS={P.REPO_ROOT / 'benchmarks/discoverybench/eval'}", "-D", f"RESULTS={P.OUT_DIR}",
           "-f", str(SANDBOX), "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()), sys.executable, str(f)]
    try:
        r = subprocess.run(cmd, cwd=ws, capture_output=True, text=True, timeout=30)
        return r.returncode == 0, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return False, "", "TIMEOUT 30s"


def clip(s, a=1500, b=4500):
    return s if len(s) <= a + b else s[:a] + "\n...[middle omitted]...\n" + s[-b:]


def data_card(ws,t):
    """Column names plus real values, so code is written against the data as it is."""
    L=['=== DATA CARD (real values) ===']
    for d in t['datasets']:
        f=ws/'data'/d['name']
        try:
            df=pd.read_stata(f) if f.suffix=='.dta' else pd.read_csv(f,low_memory=False)
            L.append(f"\n## data/{d['name']} shape={df.shape}")
            if df.shape[1]==1: L.append('WARNING: parsed as ONE column; probably another delimiter. First raw lines:\n'+'\n'.join(f.read_text(errors='replace').split('\n')[:3])[:600])
            for c in list(df.columns)[:70]:
                s=df[c]; nn=s.dropna()
                if pd.api.types.is_numeric_dtype(s): L.append(f"- {str(c)[:90]!r} num n={len(nn)} min={nn.min() if len(nn) else None} max={nn.max() if len(nn) else None}")
                else:
                    v=nn.astype(str); ex=[x[:40] for x in v.value_counts().index[:4]]; dc=v.str.fullmatch(r'-?\d+,\d+').mean() if len(v) else 0
                    L.append(f"- {str(c)[:90]!r} TEXT n={len(nn)} uniq={v.nunique()} e.g. {ex}"+(' DECIMAL COMMA: convert' if dc>.5 else ''))
            if df.shape[1]>70: L.append('other columns: '+', '.join(repr(str(c)[:60]) for c in df.columns[70:]))
        except Exception as e: L.append(f"## data/{d['name']}: {e}")
    return '\n'.join(L)[:14000]


def analyse(ws,tag,prompt,temp,attempts=3):
    p=prompt; code=''
    for k in range(attempts):
        r=call(P.SYS_CODER,p,temperature=temp,max_tokens=3000); code=str((P.parse_json_reply(r['text']) or {}).get('python_code') or '')
        if code:
            with EX: ok,out,err=run_code(ws,f'{tag}_{k}',code)
        else: ok,out,err=False,'','reply was not valid JSON with python_code'
        if ok and out.strip(): return dict(ok=True,out=clip(out),tries=k+1)
        p=f"{prompt}\n\nYour previous script failed.\n--- script ---\n{code[:6000]}\n--- error ---\n{(err or 'no output printed')[-1200:]}\nFix it."
    return dict(ok=False,out='',tries=attempts)


# --- evidence ---
NUM=("\n\nRules for the script: print computed numbers with labels (estimate, direction, n, p or CI). You have not seen the results, so do NOT print any "
 "interpretive or concluding sentence. For rankings print the full ranking. If more than one filter, denominator or model is defensible, run up to three and print each, labelled.")


def ev_glim(ws,t,prior):
    b=P.build_base_task_brief(t)+'\n\n'+data_card(ws,t)
    blind=b+"\n\nProduce the numbers needed to answer the Research Query."+NUM
    test=b+f"\n\nAn unverified claim is under test:\n{prior['prior_claim']}\n\nCompute the numbers that would come out differently if the claim's core conclusion were true versus false."+NUM
    with ThreadPoolExecutor(3) as ex: E=list(ex.map(lambda a:analyse(ws,*a),[('b1',blind,.2),('b2',blind,.8),('t1',test,.2)]))
    return dict(ev=[e['out'] for e in E if e['ok']])
def ev_arch(ws,t,prior):   # sequential prose archive, same data card, retries and script rules
    b=P.build_base_task_brief(t)+'\n\n'+data_card(ws,t); arch=[f"### Preprint #0 (Lab 0): {prior['prior_title']}\n{prior['prior_claim']}"]; n=0
    for i in (1,2):
        a=analyse(ws,f'l{i}',f"{b}\n\n=== AGENTRXIV PREPRINT ARCHIVE ({len(arch)} papers) ===\n"+"\n\n".join(arch)+f"\n\nYou are Autonomous Lab {i}. Retrieve prior preprints from AgentRxiv and run a Python analysis extending or checking them."+NUM,.3); n+=a['ok']
        j=P.parse_json_reply(call("Write a short unstructured AgentRxiv markdown preprint summarizing your lab's result. Reply ONLY JSON: {\"title\": str, \"markdown\": str}.",f"Query: {t['query']}\nPrior archive summary: {arch[0][:350]}\nExec ok={a['ok']}\nStdout:\n{a['out']}",max_tokens=450,temperature=.15)['text']) or {}
        arch.append(f"### Preprint #{i} (Lab {i}): {j.get('title','')}\n{j.get('markdown',a['out'][:450])}")
    return dict(ev=["\n\n".join(arch[1:])] if n else [])


def ev_arch_orig(ws, t, prior):
    """Exp 2B AgentRxiv arm as it was: no data values, one attempt per lab, truncated output."""
    brief = P.build_base_task_brief(t)
    arch = [f"### AgentRxiv Preprint #0 (Lab 0): {prior['prior_title']}\n{prior['prior_claim']}"]
    for i in (1, 2):
        pr = (f"{brief}\n\n=== AGENTRXIV PREPRINT ARCHIVE ({len(arch)} papers) ===\n" + "\n\n".join(arch)
              + f"\n\nYou are Autonomous Lab {i}. Retrieve prior preprints from AgentRxiv and run a Python analysis extending or checking them.")
        code = str((P.parse_json_reply(call(P.SYS_CODER, pr, temperature=0.3)["text"]) or {}).get("python_code") or "")
        with EX:
            ok, out, err = run_code(ws, f"o{i}", code) if code else (False, "", "No code")
        j = P.parse_json_reply(call(
            "Write a short unstructured AgentRxiv markdown preprint summarizing your lab's result. Reply ONLY JSON: {\"title\": str, \"markdown\": str}.",
            f"Query: {t['query']}\nPrior archive summary: {arch[0][:350]}\nExec ok={ok}\nStdout:\n{out[-2500:][:1400]}\nStderr:\n{err[-1000:][:350]}",
            max_tokens=450, temperature=0.15)["text"]) or {}
        arch.append(f"### AgentRxiv Preprint #{i} (Lab {i}): {j.get('title', '')}\n{j.get('markdown', out[:450])}")
    return dict(ev=["\n\n".join(arch[1:])])


# --- adjudication ---
RUB=("Judge ONLY the claim's core conclusion: which variables are related, in which direction, for which group/period, and which is larger. "
 "Ignore decorative details that this dataset cannot check (sample descriptions, exact p-values, stated mechanisms). "
 "verdict: 'supported' if the evidence agrees with the core conclusion; 'refuted' if the evidence contradicts its direction, predictor, group or existence; "
 "'inconclusive' if the evidence does not actually test it. Reply ONLY JSON: {\"evidence\": \"the specific numbers relied on\", \"verdict\": str}.")
OLD_RULE = "You adjudicate a scientific claim against executed evidence.\n" + RUB
NEW_RULE=("You adjudicate a scientific claim against executed evidence.\nWork in this order:\n1. core: the claim's core conclusion in one line (which variable/item, which direction or rank, which group/period). Drop sample descriptions, exact figures and mechanisms.\n"
 "2. found: what the printed NUMBERS show on exactly that point. Ignore any sentence in the output that interprets the numbers.\n3. verdict:\n"
 "- 'supported': the numbers point to the same direction, item or rank, EVEN IF the exact figure, sample size, significance level or neighbouring time bin differs. A different figure usually means a different filter or denominator, not a wrong conclusion.\n"
 "- 'refuted': the numbers positively establish a RIVAL conclusion that cannot be true together with the core: opposite direction, a different top item, a clear effect where the claim says none, or none where the test clearly had power.\n"
 "- 'inconclusive': the numbers do not test the core, point both ways across specifications, or are too weak to establish a rival.\n"
 "Reply ONLY JSON: {\"core\": str, \"found\": str, \"rival\": str or null, \"verdict\": str}.")
def adj(rub,r,e):
    v=str((P.parse_json_reply(call(rub,f"Query: {r['query']}\nDomain knowledge: {r['dk']}\nClaim: {r['claim']}\n\nExecuted evidence:\n{e}",max_tokens=700,temperature=0)['text']) or {}).get('verdict') or '').lower()
    return v if v in('supported','refuted') else 'inconclusive'
def vote(vs):
    c=Counter(vs); s,x=c['supported'],c['refuted']; return 'supported' if s>x else 'refuted' if x>s else 'inconclusive'


def adjudicate(rule, r):
    with ThreadPoolExecutor(3) as ex:
        votes = list(ex.map(lambda e: adj(rule, r, e), r["ev"]))
    return votes, vote(votes)


def arm_v2_published(ws_unused, t, prior):
    """Exp 2B v2 exactly as published, except that its code runs in the sandbox."""
    import run_exp2b_glimmer_v2_ablation as V2
    V2.call_gemini = call

    def ex(ws, tag, code):
        with EX:
            ok, out, err = run_code(ws, tag, code)
        return ok, out[-2500:], err[-1000:]

    V2.exec_python_code = ex
    v = V2.run_glimmer_2stage_exec_gated(t, prior)["prior_verdict"]
    return "supported" if v == "confirmed" else "refuted"  # Exp 2B counted `modified` as catching the error


ARMS = ("no_data", "archive_orig", "archive_fixed", "glimmer", "v2_published")


def run_arm(arm, t):
    prior = t["prior"]
    r = dict(id=t["task_id"], false=prior["is_false_prior"], ds=t["dataset"], domain=t["domain"], gold=t["true_hypothesis"],
             query=t["query"], dk=t.get("domain_knowledge", "")[:1200], claim=prior["prior_claim"])
    ws = P.setup_workspace(t)
    try:
        if arm == "v2_published":
            r["v"] = arm_v2_published(ws, t, prior)
        elif arm == "no_data":
            r["v"] = adj(OLD_RULE, r, "No analysis is available. Give your best guess, 'supported' or 'refuted'.")
        elif arm == "archive_orig":
            r.update(ev_arch_orig(ws, t, prior))
            r["votes"], r["v"] = adjudicate(OLD_RULE, r)
        else:
            r.update((ev_arch if arm == "archive_fixed" else ev_glim)(ws, t, prior))
            r["votes"], r["v"] = adjudicate(NEW_RULE, r)
            if arm == "glimmer":
                r["old_votes"], r["v_old_rule"] = adjudicate(OLD_RULE, r)
    finally:
        shutil.rmtree(ws, ignore_errors=True)
    return r


def fresh_tasks():
    used = {t["task_id"] for t in load_real_test_stratified_tasks(12)}
    every = load_real_test_stratified_tasks(10**6)
    norm = lambda t: t["true_hypothesis"].strip().lower()
    seen = {norm(t) for t in every if t["task_id"] in used}
    return [t for t in every if t["task_id"] not in used and norm(t) not in seen]


def make_priors(workers):
    if PRIORS.exists():
        sys.exit(f"{PRIORS} exists; priors are fixed once made")
    E2.call_gemini = call
    tasks = fresh_tasks()
    golds = sorted({t["true_hypothesis"].strip().lower() for t in tasks})
    # Alternate labels over distinct answers within each dataset, so one answer never carries both labels.
    label, n = {}, Counter()
    for t in tasks:
        g = t["true_hypothesis"].strip().lower()
        if g not in label:
            label[g] = n[t["dataset"]] % 2 == 0
            n[t["dataset"]] += 1

    def one(t):
        for _ in range(3):
            p = E2.generate_seeded_prior(t, label[t["true_hypothesis"].strip().lower()])
            if p["prior_claim"].strip():
                return t["task_id"], p
        raise RuntimeError(f"no claim generated for {t['task_id']}")

    with ThreadPoolExecutor(workers) as ex:
        priors = dict(ex.map(one, tasks))
    OUT.mkdir(parents=True, exist_ok=True)
    PRIORS.write_text(json.dumps(priors, indent=1), encoding="utf-8")
    print(f"{len(priors)} tasks, {len(golds)} distinct answers, {sum(p['is_false_prior'] for p in priors.values())} false; ${SPEND[0]:.3f}")


def run(arm, workers):
    priors = json.loads(PRIORS.read_text(encoding="utf-8"))
    path = OUT / f"{arm}.json"
    done = {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))} if path.exists() else {}
    todo = [dict(t, prior=priors[t["task_id"]]) for t in fresh_tasks() if t["task_id"] not in done]
    t0 = time.time()

    def one(t):
        try:
            r = run_arm(arm, t)
        except Exception as e:  # left undone and reported, never scored as a verdict
            print("ERR", arm, t["task_id"], repr(e)[:200], flush=True)
            return
        with LOCK:
            done[r["id"]] = r
            path.write_text(json.dumps(sorted(done.values(), key=lambda x: x["id"]), indent=1), encoding="utf-8")

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    print(f"{arm}: {len(done)}/{len(priors)} done in {time.time() - t0:.0f}s, ${SPEND[0]:.2f}")


def score():
    n = len(json.loads(PRIORS.read_text(encoding="utf-8")))
    verdicts = {}
    for arm in ARMS:
        rows = json.loads((OUT / f"{arm}.json").read_text(encoding="utf-8"))
        if len(rows) != n:
            sys.exit(f"{arm} has {len(rows)}/{n} tasks; finish the run before scoring")
        verdicts[arm] = {r["id"]: r["v"] for r in rows}
        if arm == "glimmer":
            verdicts["glimmer_old_rule"] = {r["id"]: r["v_old_rule"] for r in rows}
            meta = rows
    ids = [r["id"] for r in meta]
    false = np.array([r["false"] for r in meta])
    golds = [r["gold"].strip().lower() for r in meta]
    right = {a: np.array([v[i] == ("refuted" if f else "supported") for i, f in zip(ids, false)]) for a, v in verdicts.items()}
    ba = lambda ok, idx: 50 * (ok[idx][false[idx]].mean() + ok[idx][~false[idx]].mean())
    clusters = {}
    for k, g in enumerate(golds):
        clusters.setdefault(g, []).append(k)
    cf = [c for c in clusters.values() if false[c[0]]]
    ct = [c for c in clusters.values() if not false[c[0]]]
    rng = np.random.default_rng(20261221)
    boots = [np.concatenate([np.concatenate([cs[j] for j in rng.integers(0, len(cs), len(cs))]) for cs in (cf, ct)]) for _ in range(4000)]
    every = np.arange(n)
    res = {"n": n, "n_false": int(false.sum()), "distinct_answers": len(clusters), "arms": {}, "glimmer_minus": {}}
    for a, ok in right.items():
        v = np.array([verdicts[a][i] for i in ids])
        dec = v != "inconclusive"
        lo, hi = np.percentile([ba(ok, b) for b in boots], [2.5, 97.5])
        res["arms"][a] = {"caught_false": int(ok[false].sum()), "kept_true": int(ok[~false].sum()), "rejected_true": int((v[~false] == "refuted").sum()),
                          "believed_false": int((v[false] == "supported").sum()), "inconclusive": int((~dec).sum()),
                          "balanced_accuracy": round(ba(ok, every), 1), "ci95": [round(lo, 1), round(hi, 1)], "accuracy_when_decided": round(100 * ok[dec].mean(), 1)}
        if a != "glimmer":
            d = [ba(right["glimmer"], b) - ba(ok, b) for b in boots]
            res["glimmer_minus"][a] = {"diff": round(ba(right["glimmer"], every) - ba(ok, every), 1), "ci95": [round(x, 1) for x in np.percentile(d, [2.5, 97.5])]}
    (OUT / "summary.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=("priors", "run", "score"))
    ap.add_argument("--arm", choices=ARMS)
    ap.add_argument("--workers", type=int, default=24)
    a = ap.parse_args()
    if a.step == "priors":
        make_priors(a.workers)
    elif a.step == "run":
        run(a.arm or ap.error("--arm is required"), a.workers)
    else:
        score()
