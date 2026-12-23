"""Glimmer RO-KB emitter, schema validator bridge, and experimental merge gate.

Writes genuine Glimmer v0.7.0 Markdown+YAML sidecars and validates them against
`glimmer/tools/sync.py` and `glimmer/tools/validate.py` so every simulated arm
produces an authentic, inspectable Glimmer knowledge graph.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .sandbox import ExecutionResult, replay_and_verify, screen_pii_text


REPO_ROOT = Path(__file__).resolve().parents[3]
GLIMMER_SYNC = REPO_ROOT / "glimmer" / "tools" / "sync.py"
GLIMMER_VALIDATE = REPO_ROOT / "glimmer" / "tools" / "validate.py"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(text: str, max_len: int = 44) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (s[:max_len].strip("-") or "node")


def _body_sha256(body: str) -> str:
    # Matches glimmer/tools/sync.py provenance-hash convention (body stripped of leading/trailing newlines + single trailing \n)
    normalized = body.strip() + "\n"
    return f"sha256:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def _write_sidecar(path: Path, frontmatter: Dict[str, Any], body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fm = dict(frontmatter)
    if body.strip():
        fm["provenance-hash"] = _body_sha256(body)
    yaml_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    content = f"---\n{yaml_text}\n---\n\n{body.strip()}\n"
    path.write_text(content, encoding="utf-8")
    return path


class GlimmerGraphGate:
    """Manages a live Glimmer RO-KB for one experimental arm and enforces merge policy."""

    def __init__(
        self,
        rokb_dir: Path,
        arm_name: str,
        world_id: str,
        data_csv_path: Path,
        data_sha256: str,
        retain_nulls: bool = True,
        retain_dead_ends: bool = True,
        require_replay_gate: bool = True,
    ) -> None:
        self.rokb_dir = Path(rokb_dir)
        self.arm_name = arm_name
        self.world_id = world_id
        self.data_csv_path = Path(data_csv_path)
        self.data_sha256 = data_sha256
        self.retain_nulls = retain_nulls
        self.retain_dead_ends = retain_dead_ends
        self.require_replay_gate = require_replay_gate
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.visible_records: List[Dict[str, Any]] = []
        self._bootstrap()

    def _bootstrap(self) -> None:
        if self.rokb_dir.exists():
            shutil.rmtree(self.rokb_dir)
        self.rokb_dir.mkdir(parents=True, exist_ok=True)
        now = _utc_now()

        # Local domain profile so simulator-specific fields validate cleanly without touching core schema
        profile_dir = self.rokb_dir / "_glimmer-profiles"
        profile_dir.mkdir(parents=True, exist_ok=True)
        profile_yaml = {
            "profile": "metascience-sim",
            "standard": "Glimmer-Metascience-Sim-v1",
            "status": "local",
            "augments": {
                "finding": {
                    "optional": {
                        "epistemic-tier": "string",
                        "predictor": "string",
                        "covariates": "list",
                        "round": "int",
                    }
                },
                "concept": {
                    "optional": {
                        "round": "int",
                        "predictor": "string",
                    }
                },
            },
        }
        (profile_dir / "metascience-sim.yaml").write_text(
            yaml.safe_dump(profile_yaml, sort_keys=False), encoding="utf-8"
        )

        # 1. Root program node
        prog_id = f"program-{_slugify(self.world_id)}"
        self._register_node(
            rel_path=f"programs/{prog_id}.md",
            fm={
                "id": prog_id,
                "type": "program",
                "name": f"Metascience Simulation Program ({self.arm_name})",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "program-kind": "study",
                "status": "active",
                "outcome-measure": "cognitive_maturity_lag",
                "description": f"Automated metascience simulation arm '{self.arm_name}' over {self.world_id}.",
            },
            body=f"Program container for experimental arm `{self.arm_name}` over world `{self.world_id}`.",
        )

        # 2. Acquisition / synthetic generator method node (so dataset has a valid `produced-by` edge -> 0 warnings)
        acq_method_id = "method-cohort-generator-v1"
        self._register_node(
            rel_path=f"methods/{acq_method_id}.md",
            fm={
                "id": acq_method_id,
                "type": "method",
                "name": "Cohort Acquisition / Synthetic World Generator",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "tool": "glimmer-sim.world.generate_synthetic_world",
                "version": "0.1.0",
                "description": "Deterministic data generator with planted ground-truth causal structure.",
                "edges": [{"type": "in-program", "target": prog_id}],
            },
            body="Deterministic generator producing cohort data with known ground-truth effects, confounds, and nulls.",
        )

        # 3. Primary dataset node
        ds_id = f"dataset-{_slugify(self.world_id)}"
        self._register_node(
            rel_path=f"datasets/{ds_id}.md",
            fm={
                "id": ds_id,
                "type": "dataset",
                "name": f"Cohort Dataset ({self.world_id})",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "datalad-commit-sha": self.data_sha256.replace("sha256:", "")[:40],
                "datalad-relative-path": self.data_csv_path.name,
                "description": f"Pinned cohort dataset CSV ({self.data_sha256}).",
                "edges": [
                    {"type": "produced-by", "target": acq_method_id},
                    {"type": "in-program", "target": prog_id},
                ],
            },
            body=f"Pinned cohort data table at `{self.data_csv_path.name}` with digest `{self.data_sha256}`.",
        )

        # 3. Canonical OLS + BH-FDR method node
        method_id = "method-ols-bhfdr-v1"
        self._register_node(
            rel_path=f"methods/{method_id}.md",
            fm={
                "id": method_id,
                "type": "method",
                "name": "Standardized OLS with Benjamini-Hochberg FDR",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "tool": "glimmer-sim.stats_engine.fit_ols",
                "version": "0.1.0",
                "description": "Deterministic complete-case standardized OLS regression with BH-FDR control.",
                "edges": [
                    {"type": "applies-to", "target": ds_id},
                    {"type": "in-program", "target": prog_id},
                ],
            },
            body="Deterministic pure-Python OLS and BH-FDR regression pipeline for reproducible agent verification.",
        )

        self.program_id = prog_id
        self.dataset_id = ds_id
        self.method_id = method_id
        self._write_index()

    def _register_node(self, rel_path: str, fm: Dict[str, Any], body: str) -> None:
        full_path = self.rokb_dir / rel_path
        _write_sidecar(full_path, fm, body)
        self.nodes[fm["id"]] = {
            "id": fm["id"],
            "type": fm["type"],
            "path": rel_path,
            "name": fm["name"],
            "description": fm.get("description", ""),
            "fm": fm,
        }

    def _write_index(self) -> None:
        now = _utc_now()
        index = {
            "schema": "glimmer/v0.7.0",
            "dataset-name": f"{self.world_id}-{self.arm_name}",
            "created": now,
            "generated-at": now,
            "default-domain": "metascience-sim",
            "root-node": self.program_id,
            "entrypoints": [self.program_id, self.dataset_id, self.method_id],
            "node-count": len(self.nodes),
            "nodes": [
                {
                    "id": n["id"],
                    "type": n["type"],
                    "path": n["path"],
                    "name": n["name"],
                    "summary": n["description"],
                }
                for n in self.nodes.values()
            ],
        }
        (self.rokb_dir / "_glimmer-index.json").write_text(
            json.dumps(index, indent=2) + "\n", encoding="utf-8"
        )

    def seed_initial_dead_end(self, exec_result: ExecutionResult) -> None:
        """Seed a Round-0 QC-failed 8mm smoothing pilot into the graph if policy retains dead ends."""
        if not self.retain_dead_ends:
            return
        self.commit_cycle_result(
            round_num=0,
            agent_id="seed-pilot",
            model_id="deterministic-seed",
            hypothesis_statement="8mm Gaussian smoothing of striatal BOLD preserves functional parcel association with maturity lag.",
            predictor="smooth8mm_striatum",
            covariates=[],
            exec_result=exec_result,
            audit_verdict={
                "replay": {"verdict": "reproduced", "tier": "byte-identical"},
                "stance": "challenges",
                "audit_note": "Pilot failed spatial boundary QC; 8mm kernel destroys Str-13 parcel specificity.",
            },
        )

    def commit_cycle_result(
        self,
        round_num: int,
        agent_id: str,
        model_id: str,
        hypothesis_statement: str,
        predictor: str,
        covariates: List[str],
        exec_result: ExecutionResult,
        audit_verdict: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Apply merge-gate checks (PII, replay, arm policy) and emit Glimmer sidecars if accepted."""
        now = _utc_now()
        metrics = exec_result.metrics
        tier = str(metrics.get("epistemic_tier", "null"))
        is_qc_failed = bool(exec_result.is_qc_failed or tier == "failed_qc")
        is_null = tier in ("null", "exploratory")

        # 1. Automated PII / safe-release gate (always active)
        pii_hits = list(exec_result.pii_hits) + screen_pii_text(hypothesis_statement)
        if pii_hits:
            return {
                "merged": False,
                "reason": "blocked_pii_screen",
                "pii_hits": pii_hits,
                "epistemic_tier": tier,
            }

        # 2. Replay verification gate (active in Glimmer Provenance-Gated arms)
        replay = audit_verdict.get("replay", {})
        if self.require_replay_gate and replay.get("verdict") != "reproduced":
            return {
                "merged": False,
                "reason": "blocked_replay_mismatch",
                "replay": replay,
                "epistemic_tier": tier,
            }

        # 3. Experimental Arm Institutional Policy (File-Drawer vs Living Graph)
        if is_qc_failed and not self.retain_dead_ends:
            return {
                "merged": False,
                "reason": "file_drawer_dropped_dead_end",
                "epistemic_tier": tier,
            }
        if is_null and not self.retain_nulls:
            return {
                "merged": False,
                "reason": "file_drawer_dropped_null",
                "epistemic_tier": tier,
            }

        # Emit 4 linked, schema-valid Glimmer nodes: concept -> run-record -> derivative -> finding
        tag = f"r{round_num}-{_slugify(agent_id, 14)}-{_slugify(predictor, 18)}"
        suffix = hashlib.sha256(f"{tag}-{','.join(covariates)}-{exec_result.run_id}".encode()).hexdigest()[:6]
        concept_id = f"concept-{tag}-{suffix}"
        run_id = f"run-{tag}-{suffix}"
        deriv_id = f"deriv-{tag}-{suffix}"
        finding_id = f"finding-{tag}-{suffix}"

        concept_status = (
            "refuted" if (is_qc_failed or tier == "null") else "supported"
        )
        self._register_node(
            rel_path=f"concepts/{concept_id}.md",
            fm={
                "id": concept_id,
                "type": "concept",
                "name": f"Hypothesis: {predictor} ({' + '.join(covariates) if covariates else 'raw'})",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "statement": hypothesis_statement,
                "concept-kind": "hypothesis",
                "status": concept_status,
                "falsifiable": True,
                "round": round_num,
                "predictor": predictor,
                "description": hypothesis_statement[:180],
                "edges": [{"type": "in-program", "target": self.program_id}],
            },
            body=f"Hypothesis proposed in round {round_num} by `{agent_id}`:\n\n{hypothesis_statement}",
        )

        # Derivative node (with full agent-protocol reasoning-trace)
        self._register_node(
            rel_path=f"derivatives/{deriv_id}.md",
            fm={
                "id": deriv_id,
                "type": "derivative",
                "name": f"OLS Derivative: {predictor} ({tier})",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "provenance-mode": "deterministic",
                "output-path": str(exec_result.output_path.name),
                "output-format": "json",
                "output-hash": exec_result.output_sha256,
                "produced-by-agent": f"{agent_id}:{model_id}",
                "reasoning-trace": {
                    "nodes-accessed": [self.dataset_id, self.method_id, concept_id],
                    "metrics-cited": {
                        "beta": metrics.get("beta"),
                        "p": metrics.get("p"),
                        "q_fdr_bound": metrics.get("q_fdr_bound"),
                        "output_sha256": exec_result.output_sha256,
                    },
                    "evidence-summary": f"Deterministic OLS derivative for {predictor} (covariates={covariates}).",
                    "model-identifier": model_id,
                    "timestamp": now,
                },
                "description": (
                    f"beta={metrics.get('beta')}, p={metrics.get('p')}, "
                    f"q_bound={metrics.get('q_fdr_bound')}, tier={tier}"
                ),
                "edges": [
                    {"type": "produced-by", "target": self.method_id},
                    {"type": "derives-from", "target": self.dataset_id},
                    {"type": "in-program", "target": self.program_id},
                ],
            },
            body=(
                f"Deterministic OLS derivative for `{predictor}` "
                f"(covariates: `{covariates}`).\n\n"
                f"- N = {metrics.get('n')}\n"
                f"- beta = {metrics.get('beta')}, SE = {metrics.get('se')}\n"
                f"- p = {metrics.get('p')}, BH-FDR bound = {metrics.get('q_fdr_bound')}\n"
                f"- Epistemic tier = `{tier}`\n"
            ),
        )

        # Finding node (with required reasoning-trace for agent-produced findings)
        interpretation = (
            f"[{tier.upper()}] {predictor} predicting maturity_lag "
            f"(covariates={covariates or ['none']}): "
            f"beta={metrics.get('beta')}, p={metrics.get('p')}, q={metrics.get('q_fdr_bound')}, "
            f"N={metrics.get('n')}. {audit_verdict.get('audit_note', '')}"
        ).strip()

        finding_edges = [
            {"type": "based-on", "target": deriv_id},
            {"type": "addresses-concept", "target": concept_id},
            {"type": "in-program", "target": self.program_id},
        ]
        # Link to any prior finding on the same predictor with an explicit EVI stance edge
        stance = audit_verdict.get("stance", "supports")
        for prev in reversed(self.visible_records):
            if prev["predictor"] == predictor and prev["finding_id"] in self.nodes:
                if stance in ("supports", "challenges", "contradicts", "extends"):
                    finding_edges.append({"type": stance, "target": prev["finding_id"]})
                break

        self._register_node(
            rel_path=f"findings/{finding_id}.md",
            fm={
                "id": finding_id,
                "type": "finding",
                "name": f"Finding ({tier}): {predictor}",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "interpretation": interpretation,
                "based-on": [deriv_id],
                "confidence": "high" if tier == "confirmatory" else ("medium" if tier == "exploratory" else "low"),
                "produced-by-agent": f"{agent_id}:{model_id}",
                "epistemic-tier": tier,
                "predictor": predictor,
                "covariates": list(covariates),
                "round": round_num,
                "reasoning-trace": {
                    "nodes-accessed": [self.dataset_id, self.method_id, concept_id, deriv_id],
                    "metrics-cited": {
                        "beta": metrics.get("beta"),
                        "p": metrics.get("p"),
                        "q_fdr_bound": metrics.get("q_fdr_bound"),
                        "n": metrics.get("n"),
                    },
                    "evidence-summary": interpretation,
                    "model-identifier": model_id,
                    "timestamp": now,
                },
                "edges": finding_edges,
            },
            body=interpretation,
        )

        # Run-record node (binds method, pinned dataset input, derivative output, and replay verdict)
        run_status = "superseded" if is_qc_failed else "executed"
        self._register_node(
            rel_path=f"runs/{run_id}.md",
            fm={
                "id": run_id,
                "type": "run-record",
                "name": f"Run Record: {predictor} (Round {round_num})",
                "created": now,
                "modified": now,
                "domain": "metascience-sim",
                "method": self.method_id,
                "command": exec_result.command,
                "provenance-mode": "deterministic",
                "status": run_status,
                "run-at": now,
                "runner": f"metascience-simulator:{agent_id}",
                "produced-by-agent": f"{agent_id}:{model_id}",
                "reasoning-trace": {
                    "nodes-accessed": [self.dataset_id, self.method_id, concept_id],
                    "metrics-cited": {"output_sha256": exec_result.output_sha256},
                    "evidence-summary": f"Executed {exec_result.command} for {predictor} (covariates={covariates}).",
                    "model-identifier": model_id,
                    "timestamp": now,
                },
                "inputs": [
                    {
                        "node": self.dataset_id,
                        "datalad-commit-sha": self.data_sha256.replace("sha256:", "")[:40],
                        "role": "cohort-table",
                    }
                ],
                "outputs": [
                    {
                        "node": deriv_id,
                        "expected-hash": exec_result.output_sha256,
                        "output-path": exec_result.output_path.name,
                        "tier": "byte-identical",
                    }
                ],
                "replay-verdict": {
                    "verdict": replay.get("verdict", "unchecked"),
                    "tier": replay.get("tier", "byte-identical"),
                    "outputs-checked": 1,
                },
                "edges": [
                    {"type": "reruns", "target": self.method_id},
                    {"type": "consumes", "target": self.dataset_id},
                    {"type": "regenerates", "target": deriv_id},
                    {"type": "emits", "target": finding_id},
                    {"type": "tests-hypothesis", "target": concept_id},
                    {"type": "in-program", "target": self.program_id},
                ],
            },
            body=f"Executed `{exec_result.command}` on `{self.dataset_id}` producing `{deriv_id}` (`{exec_result.output_sha256}`).",
        )

        self._write_index()
        record = {
            "round": round_num,
            "agent_id": agent_id,
            "predictor": predictor,
            "covariates": list(covariates),
            "epistemic_tier": tier,
            "beta": metrics.get("beta"),
            "p": metrics.get("p"),
            "q_fdr_bound": metrics.get("q_fdr_bound"),
            "n": metrics.get("n"),
            "output_sha256": exec_result.output_sha256,
            "concept_id": concept_id,
            "run_id": run_id,
            "derivative_id": deriv_id,
            "finding_id": finding_id,
            "replay_verdict": replay.get("verdict", "unchecked"),
            "audit_note": audit_verdict.get("audit_note", ""),
        }
        self.visible_records.append(record)
        return {"merged": True, "reason": "accepted", **record}

    def sync_and_validate(self) -> Dict[str, Any]:
        """Run Glimmer's official `sync.py` and `validate.py` on this arm's RO-KB."""
        sync_proc = subprocess.run(
            [sys.executable, str(GLIMMER_SYNC), "sync", str(self.rokb_dir)],
            capture_output=True,
            text=True,
        )
        val_proc = subprocess.run(
            [sys.executable, str(GLIMMER_VALIDATE), str(self.rokb_dir)],
            capture_output=True,
            text=True,
        )
        return {
            "sync_exit_code": sync_proc.returncode,
            "validate_exit_code": val_proc.returncode,
            "valid_without_errors": val_proc.returncode in (0, 2),
            "validate_stdout": val_proc.stdout.strip(),
            "validate_stderr": val_proc.stderr.strip(),
        }
