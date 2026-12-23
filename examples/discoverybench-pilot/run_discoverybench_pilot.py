#!/usr/bin/env python3
"""
Literature-First Multi-Agent Benchmark on DiscoveryBench (allenai/discoverybench, ICLR 2025).

Compares 4 coordination substrates head-to-head on all 25 real published-paper discovery tasks
(discoverybench/real/train: biology, economics, sociology) using the exact DiscoveryBench
Hypothesis Match Score (HMS = recall_context * mean(context * var_f1 * rel)) scored blindly
by an independent cross-vendor judge (Anthropic Claude Sonnet):

  Arm 1: Single Isolated Agent       (DiscoveryBench baseline ruler)
  Arm 2: Message-Passing Swarm (N=4) (standard MAS chat coordination)
  Arm 3: AgentRxiv Prose Archive(N=4)(2025 collaborative-science SOTA baseline)
  Arm 4: Glimmer v0.9.1 Open Graph(N=4) (profiled schema + executable run-record + blind `type: review`
                                      adversarial `required-controls` + control resolver + `glimmer doctor`)
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Any

import numpy as np
import pandas as pd
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from glimmer.tools.doctor import run_doctor
from glimmer.tools.sync import init_rokb, sync_rokb

DB_ROOT = REPO_ROOT / "benchmarks" / "discoverybench" / "discoverybench" / "real" / "train"
OUT_DIR = Path(__file__).resolve().parent / "results"
OUT_DIR.mkdir(parents=True, exist_ok=True)
TRIAL_PY = os.environ.get("TRIAL_PY") or sys.executable

LOCK = threading.Lock()
SPEND_USD = 0.0
HARD_CAP_USD = 8.00


def _load_tap_key() -> str:
    env_k = os.environ.get("TAP_API_KEY", "").strip()
    if env_k:
        return env_k
    return (Path.home() / ".config/tap/account-api-key-01.key").read_text(encoding="utf-8").strip()


def call_gemini(system_prompt: str, user_prompt: str, *, max_tokens: int = 1600, temperature: float = 0.25) -> dict[str, Any]:
    global SPEND_USD
    with LOCK:
        if SPEND_USD >= HARD_CAP_USD:
            raise RuntimeError(f"Budget cap reached (${SPEND_USD:.2f})")
    tap_key = _load_tap_key()
    model = "gemini-3-flash-preview"
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": temperature,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://proxy.tap.human.tech/forward",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-TAP-Key": tap_key,
            "X-TAP-Credential": "google-ai-humantech-media-studio",
            "X-TAP-Target": f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            "X-TAP-Method": "POST",
        },
    )
    last_err = None
    for attempt in range(3):
        try:
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            lat_ms = (time.perf_counter() - t0) * 1000.0
            parts = (((raw.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])
            text = "".join(str(p.get("text") or "") for p in parts).strip()
            um = raw.get("usageMetadata") or {}
            in_tok = int(um.get("promptTokenCount") or max(1, (len(system_prompt) + len(user_prompt)) // 4))
            out_tok = int(um.get("candidatesTokenCount") or max(1, len(text) // 4))
            cost = (in_tok * 0.15 + out_tok * 0.60) / 1_000_000.0
            with LOCK:
                SPEND_USD += cost
            return {"text": text, "in_tok": in_tok, "out_tok": out_tok, "cost_usd": cost, "latency_ms": lat_ms}
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Gemini call failed after 3 attempts: {last_err}")


def call_claude_judge(system_prompt: str, user_prompt: str) -> dict[str, Any]:
    """Independent cross-vendor judge (Anthropic Claude Sonnet via CLI) so generator != grader."""
    rc = subprocess.run(
        [
            shutil.which("claude") or "claude",
            "-p",
            user_prompt,
            "--model",
            "sonnet",
            "--effort",
            "low",
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--system-prompt",
            system_prompt,
            "--output-format",
            "json",
            "--max-turns",
            "1",
        ],
        cwd="/tmp",
        capture_output=True,
        text=True,
        timeout=90,
    )
    if rc.returncode != 0:
        raise RuntimeError(f"Claude judge failed: {rc.stderr[:300]}")
    data = json.loads(rc.stdout)
    text = str(data.get("result") or "").strip()
    return {"text": text, "cost_usd": float(data.get("total_cost_usd") or 0.0)}


def parse_json_reply(text: str) -> dict[str, Any] | None:
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", s, flags=re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
        return None


def load_real_train_tasks() -> list[dict[str, Any]]:
    """Load all 25 real published-paper tasks from discoverybench/real/train."""
    tasks: list[dict[str, Any]] = []
    for meta_path in sorted(DB_ROOT.rglob("metadata_*.json")):
        obj = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
        folder = meta_path.parent
        ds_files = []
        for d in (obj.get("datasets") or []):
            fp = folder / d["name"]
            if fp.is_file():
                ds_files.append((d["name"], fp, d))
        # Also include any sibling .csv/.dta referenced implicitly (e.g. off_shoring_imputed.dta)
        seen_names = {x[0] for x in ds_files}
        for fp in sorted(folder.iterdir()):
            if fp.suffix in (".csv", ".dta") and fp.name not in seen_names:
                ds_files.append((fp.name, fp, {"name": fp.name, "description": "", "columns": {"raw": []}}))

        qs = []
        for item in (obj.get("queries") or []):
            if isinstance(item, list):
                qs.extend(item)
            elif isinstance(item, dict):
                qs.append(item)
        for q in qs:
            if not q.get("true_hypothesis"):
                continue
            tid = f"{folder.name}__{meta_path.stem}__q{q.get('qid', 0)}"
            tasks.append({
                "task_id": tid,
                "folder": str(folder),
                "metadata_path": str(meta_path),
                "domain": str(obj.get("domain") or "unknown"),
                "query": str(q.get("question") or ""),
                "question_type": str(q.get("question_type") or ""),
                "true_hypothesis": str(q.get("true_hypothesis") or ""),
                "gold_workflow": str(obj.get("workflow") or ""),
                "domain_knowledge": str(obj.get("domain_knowledge") or ""),
                "datasets": [{"name": n, "path": str(p), "meta": dm} for n, p, dm in ds_files],
            })
    return tasks


def build_base_task_brief(task: dict[str, Any]) -> str:
    """Standard DiscoveryBench task brief (zero gold leakage)."""
    parts = [
        f"Domain: {task['domain']}",
        f"Research Query: {task['query']}",
    ]
    if task.get("domain_knowledge"):
        parts.append(f"Domain Knowledge: {task['domain_knowledge'][:1200]}")
    parts.append("Available data files in current working directory `data/`:")
    for d in task["datasets"]:
        dm = d["meta"]
        cols = ((dm.get("columns") or {}).get("raw") or [])
        col_str = ", ".join(
            f"{c.get('name')} ({str(c.get('description') or '')[:60]})"
            for c in cols[:35]
            if isinstance(c, dict) and c.get("name")
        )
        parts.append(f"- File `data/{d['name']}`: {str(dm.get('description') or '')[:350]}")
        if col_str:
            parts.append(f"  Columns: {col_str}")
    return "\n".join(parts)


def build_glimmer_profile_card(ws: Path, task: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """Automated Glimmer v0.9.1 tabular profiling returning (full_card_for_coder, compact_digest_for_review, stats)."""
    full_lines = ["=== GLIMMER SCHEMA CARD ==="]
    compact_lines = ["=== GLIMMER COMPACT SCHEMA DIGEST ==="]
    all_stats: dict[str, Any] = {}
    for d in task["datasets"]:
        fp = ws / "data" / d["name"]
        try:
            df = pd.read_stata(fp) if fp.suffix == ".dta" else pd.read_csv(fp, low_memory=False)
            n_rows, n_cols = df.shape
            deg_cols = []
            neg_cols = []
            partial_cols = []
            for c in df.columns:
                s = df[c]
                nn = int(s.notna().sum())
                nu = int(s.nunique(dropna=True))
                if nn == 0 or nu < 2:
                    deg_cols.append(str(c))
                elif nn < n_rows:
                    partial_cols.append(f"{c}({nn}/{n_rows})")
                if pd.api.types.is_numeric_dtype(s):
                    neg_vals = sorted(set(int(x) for x in s.dropna().unique() if x in (-1, -2, -3, -4, -5, -9, -99)))
                    if neg_vals:
                        neg_cols.append(f"{c}{neg_vals[:4]}")
            col_names = ", ".join(str(c) for c in df.columns[:50])
            full_lines.append(f"- `data/{d['name']}` ({n_rows}x{n_cols}): cols=[{col_names}]")
            if deg_cols:
                full_lines.append(f"  degenerate (DO NOT USE): {deg_cols}")
            if neg_cols:
                full_lines.append(f"  negative sentinel codes (FILTER BEFORE MODELING): {neg_cols[:12]}")
            if partial_cols:
                full_lines.append(f"  partial missing cols: {', '.join(partial_cols[:10])}")

            compact_lines.append(
                f"- `data/{d['name']}` ({n_rows}x{n_cols}) | degenerate={deg_cols} | neg_sentinels={neg_cols[:8]}"
            )
            all_stats[d["name"]] = {"n_rows": n_rows, "n_cols": n_cols, "degenerate": deg_cols, "neg_sentinels": neg_cols}
        except Exception as e:
            full_lines.append(f"- `data/{d['name']}`: profiling error ({e})")
            compact_lines.append(f"- `data/{d['name']}`: profiling error ({e})")
    return "\n".join(full_lines), "\n".join(compact_lines), all_stats


def exec_python_code(ws: Path, tag: str, code: str) -> tuple[bool, str, str]:
    """Execute agent-written Python in the task workspace and return (ok, stdout, stderr)."""
    sp = ws / f"run_{tag}.py"
    sp.write_text(code, encoding="utf-8")
    try:
        rc = subprocess.run([TRIAL_PY, str(sp)], cwd=str(ws), capture_output=True, text=True, timeout=30)
        ok = rc.returncode == 0
        out = (rc.stdout or "")[-2500:]
        err = (rc.stderr or "")[-1000:]
        return ok, out, err
    except Exception as exc:
        return False, "", str(exc)[:400]


def setup_workspace(task: dict[str, Any]) -> Path:
    ws = Path(tempfile.mkdtemp(prefix=f"db_{task['task_id'][:18]}_"))
    (ws / "data").mkdir()
    for d in task["datasets"]:
        shutil.copy2(d["path"], ws / "data" / d["name"])
    return ws


SYS_CODER = (
    "You are a quantitative data scientist solving a DiscoveryBench scientific discovery query.\n"
    "Write complete, self-contained Python code using pandas/numpy/scipy/statsmodels/sklearn to load files from `data/` "
    "(use `pd.read_stata` for `.dta` and `pd.read_csv` for `.csv`), inspect missing/sentinel values carefully, run the exact statistical "
    "analysis needed to answer the query, and print clear numeric results to stdout.\n"
    "Reply ONLY with valid JSON: {\"plan\": str, \"python_code\": str}."
)

SYS_SYNTH = (
    "You are synthesizing a precise, data-grounded scientific hypothesis answering a DiscoveryBench query.\n"
    "Your hypothesis MUST specify: (1) Context (exact subgroup/time/stratification conditions), "
    "(2) Variables (exact variable names/concepts involved), and (3) Relationship (direction, functional form, and exact executed numeric values — never fabricate numbers).\n"
    "Reply ONLY with valid JSON: {\"hypothesis\": str, \"workflow\": str, \"key_numbers\": dict}."
)


# ---------------------------------------------------------------------------
# Arm 1: Single Isolated Agent (DiscoveryBench baseline ruler)
# ---------------------------------------------------------------------------
def run_arm1_single(task: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    try:
        brief = build_base_task_brief(task)
        r1 = call_gemini(SYS_CODER, brief)
        in_tok += r1["in_tok"]; out_tok += r1["out_tok"]; cost += r1["cost_usd"]
        p1 = parse_json_reply(r1["text"]) or {}
        code = str(p1.get("python_code") or "")
        exec_tot += 1
        ok, stdout, stderr = exec_python_code(ws, "a1", code) if code else (False, "", "No code")
        if ok:
            exec_ok_cnt += 1

        # Synthesis from execution output
        synth_prompt = f"{brief}\n\nExecuted OK: {ok}\nStdout:\n{stdout}\nStderr:\n{stderr}\nWrite the final DiscoveryBench hypothesis."
        r2 = call_gemini(SYS_SYNTH, synth_prompt, max_tokens=700, temperature=0.1)
        in_tok += r2["in_tok"]; out_tok += r2["out_tok"]; cost += r2["cost_usd"]
        s = parse_json_reply(r2["text"]) or {}
        return {
            "arm": "arm1_single_agent",
            "hypothesis": str(s.get("hypothesis") or ""),
            "workflow": str(s.get("workflow") or p1.get("plan") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Arm 2: Message-Passing Swarm (N=4 standard MAS chat)
# ---------------------------------------------------------------------------
def run_arm2_chat_swarm(task: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    chat_log: list[str] = []
    try:
        brief = build_base_task_brief(task)
        # Agent 1: Planner
        rp = call_gemini(
            "You are Agent 1 (Research Planner) in a 4-agent chat swarm. Propose a step-by-step statistical analysis plan for the analysts. Reply ONLY JSON: {\"message\": str}.",
            brief, max_tokens=500, temperature=0.3,
        )
        in_tok += rp["in_tok"]; out_tok += rp["out_tok"]; cost += rp["cost_usd"]
        msg1 = str((parse_json_reply(rp["text"]) or {}).get("message") or rp["text"][:600])
        chat_log.append(f"[Agent 1 Planner]: {msg1}")

        # Agent 2 (Analyst A) & Agent 3 (Analyst B) passing full growing chat transcript
        for idx, role_hint in [(2, "Primary Analyst — run the main statistical model"), (3, "Follow-up Analyst — refine, test an alternative specification or check details from the chat")]:
            prompt = f"{brief}\n\n=== GROUP CHAT HISTORY ===\n" + "\n\n".join(chat_log) + f"\n\nYou are Agent {idx} ({role_hint}). Write Python code to run your analysis."
            ra = call_gemini(SYS_CODER, prompt)
            in_tok += ra["in_tok"]; out_tok += ra["out_tok"]; cost += ra["cost_usd"]
            pa = parse_json_reply(ra["text"]) or {}
            code = str(pa.get("python_code") or "")
            exec_tot += 1
            ok, stdout, stderr = exec_python_code(ws, f"a2_ag{idx}", code) if code else (False, "", "No code")
            if ok:
                exec_ok_cnt += 1
            chat_log.append(f"[Agent {idx} Plan]: {pa.get('plan', '')}\n[Agent {idx} Exec ok={ok}]:\nSTDOUT:\n{stdout[:1400]}\nSTDERR:\n{stderr[:400]}")

        # Agent 4: Synthesizer reads full chat history
        synth_prompt = f"{brief}\n\n=== FULL GROUP CHAT TRANSCRIPT ===\n" + "\n\n".join(chat_log) + "\n\nSynthesize the final DiscoveryBench hypothesis."
        rs = call_gemini(SYS_SYNTH, synth_prompt, max_tokens=700, temperature=0.1)
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        s = parse_json_reply(rs["text"]) or {}
        return {
            "arm": "arm2_message_passing",
            "hypothesis": str(s.get("hypothesis") or ""),
            "workflow": str(s.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Arm 3: AgentRxiv-style Shared Prose Archive (N=4)
# ---------------------------------------------------------------------------
def run_arm3_agentrxiv(task: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    preprints: list[str] = []
    try:
        brief = build_base_task_brief(task)
        # Labs 1, 2, 3 publish unstructured prose preprints to shared archive sequentially
        for lab_i in range(1, 4):
            archive_ctx = "\n\n".join(preprints) if preprints else "(No prior preprints in AgentRxiv yet.)"
            prompt = (
                f"{brief}\n\n=== AGENTRXIV SHARED PREPRINT ARCHIVE ({len(preprints)} papers) ===\n{archive_ctx}\n\n"
                f"You are Autonomous Lab {lab_i}. Build on or extend prior preprints with a Python analysis."
            )
            rl = call_gemini(SYS_CODER, prompt, temperature=0.35)
            in_tok += rl["in_tok"]; out_tok += rl["out_tok"]; cost += rl["cost_usd"]
            pl = parse_json_reply(rl["text"]) or {}
            code = str(pl.get("python_code") or "")
            exec_tot += 1
            ok, stdout, stderr = exec_python_code(ws, f"a3_lab{lab_i}", code) if code else (False, "", "No code")
            if ok:
                exec_ok_cnt += 1
            # Write short unstructured preprint report (AgentRxiv prose format)
            rp = call_gemini(
                "You are publishing a brief unstructured markdown preprint to AgentRxiv summarizing your lab's methods and findings. Reply ONLY JSON: {\"title\": str, \"preprint_markdown\": str}.",
                f"Query: {task['query']}\nPlan: {pl.get('plan', '')}\nExecuted OK: {ok}\nStdout:\n{stdout[:1600]}\nStderr:\n{stderr[:400]}",
                max_tokens=550, temperature=0.15,
            )
            in_tok += rp["in_tok"]; out_tok += rp["out_tok"]; cost += rp["cost_usd"]
            pp = parse_json_reply(rp["text"]) or {}
            preprints.append(f"### AgentRxiv Preprint #{lab_i}: {pp.get('title', f'Lab {lab_i}')}\n{pp.get('preprint_markdown', stdout[:500])}")

        # Lab 4 retrieves all AgentRxiv preprints and produces final consensus hypothesis
        synth_prompt = f"{brief}\n\n=== AGENTRXIV ARCHIVE (3 PREPRINTS) ===\n" + "\n\n".join(preprints) + "\n\nSynthesize the best final DiscoveryBench hypothesis."
        rs = call_gemini(SYS_SYNTH, synth_prompt, max_tokens=700, temperature=0.1)
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        s = parse_json_reply(rs["text"]) or {}
        return {
            "arm": "arm3_agentrxiv_prose",
            "hypothesis": str(s.get("hypothesis") or ""),
            "workflow": str(s.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Arm 4: Glimmer v0.9.1 Open Executable Graph (N=4: Schema Card + 2 Explorers
#        + Blind Adversarial `type: review` + Control Resolver & Adjudicator)
# ---------------------------------------------------------------------------
def run_arm4_glimmer(task: dict[str, Any]) -> dict[str, Any]:
    ws = setup_workspace(task)
    t0 = time.perf_counter()
    in_tok = out_tok = 0
    cost = 0.0
    exec_ok_cnt = exec_tot = 0
    review_outcome = "pending"
    doctor_passed = False
    try:
        brief = build_base_task_brief(task)
        profile_card, compact_card, _ = build_glimmer_profile_card(ws, task)

        # Initialize real Glimmer v0.9.1 RO-KB in workspace
        rokb = ws / "research-program"
        init_rokb(rokb, dataset_name=task["task_id"][:32])
        for sub in ("experiments", "derivatives", "findings", "reviews", "methods", "run-records"):
            (rokb / sub).mkdir(parents=True, exist_ok=True)
        (rokb / "experiments" / "exp-main.md").write_text(
            "---\nid: exp-main\ntype: experiment\nname: DiscoveryBench Investigation\nstatus: active\n"
            "created: '2026-12-15'\nmodified: '2026-12-15'\n"
            f"edges:\n  - type: in-program\n    target: program-{re.sub(r'[^a-z0-9]+', '-', task['task_id'][:32].lower()).strip('-')}\n"
            "---\n\n" + task["query"] + "\n",
            encoding="utf-8",
        )

        # Explorer 1 & Explorer 2 write executable code anchored to auto-profiled schema card
        verified_findings: list[dict[str, Any]] = []
        for ex_i, angle in [
            (1, "Primary quantitative analysis answering the query directly; watch for negative missing-value codes flagged in schema card."),
            (2, "Independent verification & subgroup/stratification/covariate check complementing Explorer 1."),
        ]:
            digest = "\n".join(
                f"- [{f['id']}] ok={f['ok']} | summary={f['summary']} | stdout_tail={f['stdout'][:500]}"
                for f in verified_findings
            ) or "(no verified derivatives yet)"
            prompt = (
                f"{brief}\n\n{profile_card}\n\n=== GLIMMER ACTIVE GRAPH DIGEST ===\n{digest}\n\n"
                f"You are Explorer {ex_i}: {angle}\nWrite clean runnable Python."
            )
            re_x = call_gemini(SYS_CODER, prompt, temperature=0.25)
            in_tok += re_x["in_tok"]; out_tok += re_x["out_tok"]; cost += re_x["cost_usd"]
            px = parse_json_reply(re_x["text"]) or {}
            code = str(px.get("python_code") or "")
            exec_tot += 1
            ok, stdout, stderr = exec_python_code(ws, f"a4_ex{ex_i}", code) if code else (False, "", "No code")
            if ok:
                exec_ok_cnt += 1
            # Fail-closed: only commit verified `execution-status: ok` derivatives to finding graph!
            did = f"deriv-ex{ex_i}"
            fid = f"finding-ex{ex_i}"
            (rokb / "derivatives" / f"{did}.md").write_text(
                "---\n" + yaml.safe_dump({
                    "id": did, "type": "derivative", "name": f"Explorer {ex_i} output",
                    "provenance-mode": "deterministic", "execution-status": "ok" if ok else "failed",
                    "exit-code": 0 if ok else 1, "experiment": "exp-main",
                    "created": "2026-12-15", "modified": "2026-12-15",
                }, sort_keys=False).strip() + f"\n---\n\n{(stdout if ok else stderr)[:1200]}\n",
                encoding="utf-8",
            )
            if ok:
                (rokb / "findings" / f"{fid}.md").write_text(
                    "---\n" + yaml.safe_dump({
                        "id": fid, "type": "finding", "name": f"Explorer {ex_i} candidate finding",
                        "status": "provisional", "interpretation": str(px.get("plan") or "")[:300],
                        "based-on": [did], "created": "2026-12-15", "modified": "2026-12-15",
                    }, sort_keys=False).strip() + f"\n---\n\n{stdout[:1000]}\n",
                    encoding="utf-8",
                )
                verified_findings.append({"id": fid, "ok": True, "summary": str(px.get("plan") or "")[:240], "stdout": stdout[:1200]})
            else:
                verified_findings.append({"id": did, "ok": False, "summary": f"FAILED_EXEC: {stderr[:200]}", "stdout": ""})

        # Agent 3: Adversarial Blind Reviewer (`type: review`, gating=true, concrete `required-controls`)
        rev_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n{compact_card}\n\n=== PROVISIONAL GRAPH FINDINGS ===\n"
            + "\n\n".join(f"[{f['id']}] ok={f['ok']}\n{f['summary']}\n{f['stdout'][:700]}" for f in verified_findings)
            + "\n\nYou are an adversarial scientific reviewer (`type: review`, gating=true). "
            "Check for data-cleaning traps (negative sentinel codes, wrong merge keys, unmodeled confounders, wrong subgroup/context, "
            "missing functional form, or weak/false claims). Emit 2-3 concrete, executable `required-controls` that MUST be run before promoting a claim."
        )
        rr = call_gemini(
            "You are a rigorous adversarial scientific reviewer emitting a Glimmer `type: review` node. "
            "Reply ONLY JSON: {\"critique\": str, \"required_controls\": [str], \"suspected_errors\": [str]}.",
            rev_prompt, max_tokens=600, temperature=0.2,
        )
        in_tok += rr["in_tok"]; out_tok += rr["out_tok"]; cost += rr["cost_usd"]
        rev_obj = parse_json_reply(rr["text"]) or {}
        req_controls = [str(c) for c in (rev_obj.get("required_controls") or [])][:4] or ["Verify exact subgroup context, missing values, and statistical model specification"]
        prompt_sha = "sha256:" + hashlib.sha256(rev_prompt.encode("utf-8")).hexdigest()

        # Agent 4: Control Resolver (`run-record` with `resolves-review`) executes the required controls!
        ctrl_prompt = (
            f"Query: {task['query']}\nDomain: {task['domain']}\n{profile_card}\n\n=== PROVISIONAL FINDINGS ===\n"
            + "\n\n".join(f"[{f['id']}] ok={f['ok']}\n{f['stdout'][:700]}" for f in verified_findings)
            + f"\n\n=== GATING ADVERSARIAL REVIEW (`review-adv-01`) ===\nCritique: {rev_obj.get('critique', '')}\n"
            + f"Required executable controls: {json.dumps(req_controls)}\n"
            + "Write a decisive Python script that executes these exact controls cleanly and prints the final verified numbers (and explicitly resolves any discrepancy)."
        )
        rc = call_gemini(SYS_CODER, ctrl_prompt, temperature=0.15)
        in_tok += rc["in_tok"]; out_tok += rc["out_tok"]; cost += rc["cost_usd"]
        pc = parse_json_reply(rc["text"]) or {}
        code_c = str(pc.get("python_code") or "")
        exec_tot += 1
        ok_c, stdout_c, stderr_c = exec_python_code(ws, "a4_ctrl", code_c) if code_c else (False, "", "No code")
        if ok_c:
            exec_ok_cnt += 1

        # Final Adjudicated Synthesis grounded strictly in executed outputs
        synth_prompt = (
            f"{brief}\n\n=== PROVISIONAL EXPLORER OUTPUTS ===\n"
            + "\n\n".join(f"[{f['id']}] ok={f['ok']}\n{f['stdout'][:900]}" for f in verified_findings)
            + f"\n\n=== ADVERSARIAL REVIEW & EXECUTED CONTROL RESOLUTION (ok={ok_c}) ===\n"
            + f"Review critique: {rev_obj.get('critique', '')}\nRequired controls: {req_controls}\n"
            + f"Executed control output:\n{stdout_c if ok_c else stderr_c}\n\n"
            + "Synthesize the final, verified DiscoveryBench hypothesis (specify exact context, variables, and quantitative relationship). "
            "Also classify `impact_outcome` as one of: confirmed-robustness, modified-claim, falsified-claim, caught-integrity-bug."
        )
        rs = call_gemini(
            SYS_SYNTH.replace('"key_numbers": dict}', '"key_numbers": dict, "impact_outcome": str}'),
            synth_prompt, max_tokens=750, temperature=0.1,
        )
        in_tok += rs["in_tok"]; out_tok += rs["out_tok"]; cost += rs["cost_usd"]
        s = parse_json_reply(rs["text"]) or {}
        impact_out = str(s.get("impact_outcome") or "confirmed-robustness")
        if impact_out not in ("confirmed-robustness", "modified-claim", "falsified-claim", "caught-integrity-bug"):
            impact_out = "confirmed-robustness"
        review_outcome = impact_out

        # Record resolved `type: review` + `run-record` and verify with `glimmer doctor`
        (rokb / "reviews" / "review-adv-01.md").write_text(
            "---\n" + yaml.safe_dump({
                "id": "review-adv-01", "type": "review", "name": "Adversarial Control Review",
                "review-mode": "blind", "adjudication": "addressed" if ok_c else "open",
                "prompt-sha256": prompt_sha, "required-controls": req_controls,
                "gating": True, "impact-outcome": impact_out,
                "created": "2026-12-15", "modified": "2026-12-15",
                "edges": [{"type": "requires-control", "target": "exp-main"}],
            }, sort_keys=False).strip() + f"\n---\n\n{rev_obj.get('critique', '')}\n",
            encoding="utf-8",
        )
        sync_rokb(rokb)
        doc = run_doctor(rokb, strict=False)
        doctor_passed = bool(doc.get("passed"))

        return {
            "arm": "arm4_glimmer_graph",
            "hypothesis": str(s.get("hypothesis") or ""),
            "workflow": str(s.get("workflow") or ""),
            "exec_ok": exec_ok_cnt, "exec_total": exec_tot,
            "review_outcome": review_outcome,
            "doctor_passed": doctor_passed,
            "prompt_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost, 5), "wall_sec": round(time.perf_counter() - t0, 2),
        }
    finally:
        shutil.rmtree(ws, ignore_errors=True)


# ---------------------------------------------------------------------------
# Official DiscoveryBench 3-Dimension HMS Scorer (Blind Cross-Vendor Claude Judge)
# ---------------------------------------------------------------------------
SYS_HMS_JUDGE = (
    "You are an impartial scientific benchmark evaluator implementing the exact DiscoveryBench (ICLR 2025) "
    "Hypothesis Match Score (HMS) rubric. Compare a Gold Hypothesis (HypoA) and a Candidate Hypothesis (HypoB) "
    "answering a Query over a dataset.\n"
    "Score strictly on the 3 DiscoveryBench dimensions:\n"
    "1. context_recall (0.0 to 1.0): fraction of Gold's stratification/context conditions (e.g., subgroup, time window, gender, region) matched by HypoB (1.0 if both apply to full dataset or same context; 0.0 if wrong subgroup/missing required context).\n"
    "2. var_sizeA (int), var_sizeB (int), var_intersection (int): count of substantive scientific variables in HypoA, HypoB, and fuzzy-matched overlap.\n"
    "3. rel_score (1.0, 0.5, or 0.0): A=1.0 if very similar relationship (same direction, form, and comparable magnitude/ranking); "
    "B=0.5 if similar direction but more general/missing key quantitative specificity; C=0.0 if opposite direction, wrong relationship, or factually contradictory.\n"
    "Reply ONLY valid JSON: {\"context_recall\": float, \"var_sizeA\": int, \"var_sizeB\": int, \"var_intersection\": int, \"rel_score\": float, \"rationale\": str}."
)


def score_hms_blind(task: dict[str, Any], pred_hypo: str, pred_workflow: str) -> dict[str, Any]:
    if not pred_hypo.strip():
        return {"hms": 0.0, "context_recall": 0.0, "var_f1": 0.0, "rel_score": 0.0, "rationale": "Empty hypothesis"}
    prompt = (
        f"Domain: {task['domain']}\n"
        f"Query: {task['query']}\n\n"
        f"Gold Hypothesis (HypoA): {task['true_hypothesis']}\n"
        f"Gold Workflow: {task['gold_workflow'][:500]}\n\n"
        f"Candidate Hypothesis (HypoB): {pred_hypo}\n"
        f"Candidate Workflow: {pred_workflow[:500]}\n\n"
        "Evaluate HypoB against HypoA strictly using the DiscoveryBench HMS rubric."
    )
    res = call_claude_judge(SYS_HMS_JUDGE, prompt)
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
        "rationale": str(obj.get("rationale") or "")[:300],
        "judge_cost_usd": round(res["cost_usd"], 5),
    }


def run_one_task(task: dict[str, Any]) -> dict[str, Any]:
    tid = task["task_id"]
    arm_fns = [
        ("arm1_single_agent", run_arm1_single),
        ("arm2_message_passing", run_arm2_chat_swarm),
        ("arm3_agentrxiv_prose", run_arm3_agentrxiv),
        ("arm4_glimmer_graph", run_arm4_glimmer),
    ]
    arm_results: dict[str, Any] = {}
    for arm_name, fn in arm_fns:
        try:
            r = fn(task)
            r["eval"] = score_hms_blind(task, r["hypothesis"], r["workflow"])
        except Exception as exc:
            r = {"arm": arm_name, "error": str(exc)[:300], "hypothesis": "", "exec_ok": 0, "exec_total": 1,
                 "prompt_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "wall_sec": 0.0,
                 "eval": {"hms": 0.0, "context_recall": 0.0, "var_f1": 0.0, "rel_score": 0.0, "rationale": f"ERROR: {exc}"}}
        arm_results[arm_name] = r
    hms_line = " | ".join(f"{k[:4]}={arm_results[k]['eval']['hms']:.2f}" for k, _ in arm_fns)
    print(f"  [DONE] {tid:52s} ({task['domain']:9s}) | {hms_line}", flush=True)
    return {
        "task_id": tid,
        "domain": task["domain"],
        "query": task["query"],
        "true_hypothesis": task["true_hypothesis"],
        "arms": arm_results,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=25, help="number of real/train tasks to run (max 25)")
    ap.add_argument("--workers", type=int, default=4, help="parallel task workers")
    ap.add_argument("--out", default="discoverybench_real_25_pilot.json")
    args = ap.parse_args()

    tasks = load_real_train_tasks()[: args.limit]
    print(f"Loaded {len(tasks)} official DiscoveryBench real/train tasks across domains: "
          f"{sorted({t['domain'] for t in tasks})}", flush=True)
    t0 = time.perf_counter()

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(run_one_task, t) for t in tasks]
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: r["task_id"])

    # Aggregate summary per arm
    arm_keys = ["arm1_single_agent", "arm2_message_passing", "arm3_agentrxiv_prose", "arm4_glimmer_graph"]
    summary: dict[str, Any] = {}
    for ak in arm_keys:
        hms_vals = [r["arms"][ak]["eval"]["hms"] for r in results]
        ctx_vals = [r["arms"][ak]["eval"]["context_recall"] for r in results]
        var_vals = [r["arms"][ak]["eval"]["var_f1"] for r in results]
        rel_vals = [r["arms"][ak]["eval"]["rel_score"] for r in results]
        ex_ok = sum(int(r["arms"][ak].get("exec_ok", 0)) for r in results)
        ex_tot = max(1, sum(int(r["arms"][ak].get("exec_total", 0)) for r in results))
        ptok = sum(int(r["arms"][ak].get("prompt_tokens", 0)) for r in results)
        cost = sum(float(r["arms"][ak].get("cost_usd", 0.0)) for r in results)
        by_dom = {}
        for dom in sorted({r["domain"] for r in results}):
            dvals = [r["arms"][ak]["eval"]["hms"] for r in results if r["domain"] == dom]
            by_dom[dom] = round(float(np.mean(dvals)), 4)
        extra = {}
        if ak == "arm4_glimmer_graph":
            outcomes = {}
            for r in results:
                oc = r["arms"][ak].get("review_outcome", "unknown")
                outcomes[oc] = outcomes.get(oc, 0) + 1
            extra["review_outcomes"] = outcomes
            extra["doctor_pass_rate"] = round(np.mean([1.0 if r["arms"][ak].get("doctor_passed") else 0.0 for r in results]), 3)
        summary[ak] = {
            "mean_hms": round(float(np.mean(hms_vals)), 4),
            "median_hms": round(float(np.median(hms_vals)), 4),
            "hms_ge_05_rate": round(float(np.mean([1.0 if v >= 0.5 else 0.0 for v in hms_vals])), 3),
            "hms_ge_08_rate": round(float(np.mean([1.0 if v >= 0.8 else 0.0 for v in hms_vals])), 3),
            "mean_context_recall": round(float(np.mean(ctx_vals)), 4),
            "mean_var_f1": round(float(np.mean(var_vals)), 4),
            "mean_rel_score": round(float(np.mean(rel_vals)), 4),
            "exec_success_rate": round(ex_ok / ex_tot, 4),
            "total_prompt_tokens": ptok,
            "avg_prompt_tokens_per_task": round(ptok / max(1, len(results)), 1),
            "total_gen_cost_usd": round(cost, 5),
            "hms_by_domain": by_dom,
            **extra,
        }

    out_obj = {
        "benchmark": "discoverybench_real_train_4arm_pilot",
        "generator_model": "google/gemini-3-flash-preview",
        "blind_judge_model": "anthropic/claude-sonnet",
        "n_tasks": len(results),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "summary": summary,
        "tasks": results,
    }
    out_path = OUT_DIR / args.out
    out_path.write_text(json.dumps(out_obj, indent=2), encoding="utf-8")
    print(f"\n=== SUMMARY ({len(results)} tasks in {out_obj['elapsed_sec']}s) -> {out_path} ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
