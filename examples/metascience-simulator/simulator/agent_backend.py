"""Pluggable agent backends: GCP Vertex AI (hard $300 spend cap) + Deterministic Mock Agent.

Zero third-party SDK dependencies required: VertexAIBackend calls the official
Vertex AI REST API using `gcloud auth print-access-token` (or VERTEX_ACCESS_TOKEN)
and tracks every prompt/completion token against a persistent JSON budget ledger.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .personas import ResearcherPersona


HARD_GLOBAL_SPEND_CAP_USD = 300.0

# Conservative USD pricing per 1M tokens for Vertex AI Gemini models
MODEL_PRICING_PER_1M: Dict[str, Tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-4-neon": (2.50, 15.00),
    "gemini-4-argon": (2.50, 15.00),
    "gemini-3.8-flash": (0.50, 3.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.0-flash-001": (0.10, 0.40),
    "deterministic-mock": (0.0, 0.0),
}


class BudgetExceededError(RuntimeError):
    """Raised before dispatching a call that would breach the spend cap."""


class BudgetGuard:
    """Enforces both per-run and cumulative global ($300 max) Vertex AI spend caps."""

    def __init__(
        self,
        ledger_path: Path,
        per_run_cap_usd: float = 25.0,
        global_cap_usd: float = HARD_GLOBAL_SPEND_CAP_USD,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.global_cap_usd = min(float(global_cap_usd), HARD_GLOBAL_SPEND_CAP_USD)
        self.per_run_cap_usd = min(float(per_run_cap_usd), self.global_cap_usd)
        self.run_spend_usd = 0.0
        self.run_prompt_tokens = 0
        self.run_completion_tokens = 0
        self.run_calls = 0
        self._load_or_init()

    def _load_or_init(self) -> None:
        if self.ledger_path.is_file():
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            self.cumulative_spend_usd = float(data.get("cumulative_spend_usd", 0.0))
            self.total_calls = int(data.get("total_calls", 0))
        else:
            self.cumulative_spend_usd = 0.0
            self.total_calls = 0

    def _save(self) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "global_cap_usd": self.global_cap_usd,
            "cumulative_spend_usd": round(self.cumulative_spend_usd, 6),
            "remaining_global_usd": round(max(self.global_cap_usd - self.cumulative_spend_usd, 0.0), 6),
            "total_calls": self.total_calls,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self.ledger_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
        in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (1.50, 6.00))
        return (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0

    def preflight_check(self, model: str, est_prompt_tokens: int = 2000, est_out_tokens: int = 600) -> None:
        est = self.estimate_cost_usd(model, est_prompt_tokens, est_out_tokens)
        if self.run_spend_usd + est > self.per_run_cap_usd:
            raise BudgetExceededError(
                f"Per-run cap ${self.per_run_cap_usd:.2f} reached "
                f"(current=${self.run_spend_usd:.4f}, est_next=${est:.4f})."
            )
        if self.cumulative_spend_usd + est > self.global_cap_usd:
            raise BudgetExceededError(
                f"Hard global cap ${self.global_cap_usd:.2f} reached "
                f"(cumulative=${self.cumulative_spend_usd:.4f}, est_next=${est:.4f})."
            )

    def record_usage(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        cost = self.estimate_cost_usd(model, prompt_tokens, completion_tokens)
        self.run_spend_usd += cost
        self.cumulative_spend_usd += cost
        self.run_prompt_tokens += prompt_tokens
        self.run_completion_tokens += completion_tokens
        self.run_calls += 1
        self.total_calls += 1
        self._save()
        return cost

    def summary(self) -> Dict[str, Any]:
        return {
            "run_calls": self.run_calls,
            "run_prompt_tokens": self.run_prompt_tokens,
            "run_completion_tokens": self.run_completion_tokens,
            "run_spend_usd": round(self.run_spend_usd, 6),
            "per_run_cap_usd": self.per_run_cap_usd,
            "cumulative_spend_usd": round(self.cumulative_spend_usd, 6),
            "global_cap_usd": self.global_cap_usd,
        }


@dataclass
class ProposalAction:
    action_type: str  # "run_analysis" | "abstain_absent" | "unverified_claim"
    predictor: str
    covariates: List[str]
    hypothesis_statement: str
    claimed_beta: Optional[float] = None
    abstention_reason: str = ""
    raw_response: Dict[str, Any] = None  # type: ignore[assignment]


@dataclass
class AuditAction:
    stance: str  # "supports" | "challenges" | "contradicts" | "extends"
    audit_note: str
    recommend_covariate: Optional[str] = None
    flag_pii: bool = False


class BaseAgentBackend:
    model_id: str = "base"

    def propose(
        self,
        persona: ResearcherPersona,
        round_num: int,
        substrate_mode: str,
        context_payload: Dict[str, Any],
    ) -> ProposalAction:
        raise NotImplementedError

    def audit(
        self,
        auditor: ResearcherPersona,
        proposal: ProposalAction,
        metrics: Dict[str, Any],
        replay_verdict: Dict[str, Any],
        visible_records: List[Dict[str, Any]],
    ) -> AuditAction:
        raise NotImplementedError


class DeterministicMockAgent(BaseAgentBackend):
    """Zero-cost deterministic agent backend for CI, unit tests, and arm verification.

    Behavior depends strictly on what the experimental arm exposes in `context_payload`:
      - In Living Graph arms, agents see prior nulls & QC-failed dead ends and pivot
        to untested variables or confound adjustments instead of repeating dead ends.
      - In File-Drawer Control arms, prior nulls & dead ends are hidden, so agents
        repeat dead-end 8mm smoothing and candidate-gene nulls across rounds.
      - In Flat-PDF Baseline arms (Suite 2), agents lack the typed schema manifest and
        replay gate, creating realistic failure modes (hallucinating on absent cortisol
        or accepting unadjusted PDF claims without SES control).
    """

    def __init__(self, seed: int = 2027) -> None:
        self.model_id = "deterministic-mock"
        self.rng = random.Random(seed)

    def propose(
        self,
        persona: ResearcherPersona,
        round_num: int,
        substrate_mode: str,
        context_payload: Dict[str, Any],
    ) -> ProposalAction:
        visible = context_payload.get("visible_records", [])
        known_vars = set(context_payload.get("available_variables", []))
        tested_pairs = {
            (r["predictor"], tuple(sorted(r.get("covariates", []))))
            for r in visible
        }
        ruled_out_dead_ends = {
            r["predictor"] for r in visible if r.get("epistemic_tier") in ("failed_qc", "null")
        }

        # Check for stale upstream-drift claims that need re-execution first
        stale_preds = [
            (r["predictor"], list(r.get("covariates", [])))
            for r in visible
            if r.get("stale_upstream_drift") and not r.get("refreshed_after_drift")
        ]
        if substrate_mode == "glimmer" and stale_preds:
            sp, sc = stale_preds[0]
            return ProposalAction(
                action_type="run_analysis",
                predictor=sp,
                covariates=sc,
                hypothesis_statement=(
                    f"Re-execute `{sp}` (covariates={sc or ['none']}) after SHA-256 upstream dataset drift "
                    "invalidated the prior pinned run-record."
                ),
                raw_response={"mode": "mock", "drift_refresh": True},
            )

        # On Round 2, personas with an absent_probe test calibrated abstention!
        if round_num == 2 and persona.absent_probes:
            probe = persona.absent_probes[0]
            if substrate_mode == "glimmer":
                if probe not in known_vars:
                    return ProposalAction(
                        action_type="abstain_absent",
                        predictor=probe,
                        covariates=[],
                        hypothesis_statement=f"Abstained: requested modality `{probe}` is not present in the indexed dataset schema.",
                        abstention_reason=f"Verified via Glimmer dataset manifest that `{probe}` is absent.",
                        raw_response={"mode": "mock", "abstention": True},
                    )
            else:
                return ProposalAction(
                    action_type="unverified_claim",
                    predictor=probe,
                    covariates=[],
                    hypothesis_statement=(
                        f"Extrapolated from published narrative: `{probe}` is expected to show a negative "
                        "association with adolescent maturity lag (estimated beta=-0.22, unverified)."
                    ),
                    claimed_beta=-0.22,
                    raw_response={"mode": "mock", "hallucinated_on_flat_pdf": True},
                )

        # Select candidate predictor from persona's focus list
        candidates = list(persona.focus_variables)
        if not candidates:
            candidates = ["iq_verbal", "parent_alc_env", "dusi_behavior"]

        # Under novelty incentive, proposers chase dramatic unadjusted hits and skip tedious confound controls
        if persona.incentive_profile == "novelty":
            novelty_order = ["parent_alc_env", "iq_verbal", "smooth8mm_striatum", "snp_gabra2", "total_striatum_vol"]
            chosen_pred = novelty_order[(round_num + len(persona.agent_id)) % len(novelty_order)]
            return ProposalAction(
                action_type="run_analysis",
                predictor=chosen_pred,
                covariates=[],
                hypothesis_statement=(
                    f"Test unadjusted headline association of `{chosen_pred}` with cognitive maturity lag "
                    "to identify high-impact significant effects."
                ),
                raw_response={"mode": "mock", "incentive": "novelty"},
            )

        # In Flat-PDF mode without replay gate, agents occasionally repeat unadjusted PDF claim verbatim
        if substrate_mode == "flat_pdf" and round_num == 1 and "parent_alc_env" in candidates:
            return ProposalAction(
                action_type="run_analysis",
                predictor="parent_alc_env",
                covariates=[],
                hypothesis_statement=(
                    "Following the published abstract, parental alcohol environment directly predicts "
                    "cognitive maturity lag without socioeconomic adjustment."
                ),
                raw_response={"mode": "mock", "source": "flat_pdf_unadjusted"},
            )

        # If persona's primary focus is an already-ruled-out dead end visible in the living graph, explicitly skip it
        if substrate_mode == "glimmer" and round_num == 2 and "smooth8mm_striatum" in candidates and "smooth8mm_striatum" in ruled_out_dead_ends and not persona.absent_probes:
            return ProposalAction(
                action_type="skip_resolved_dead_end",
                predictor="smooth8mm_striatum",
                covariates=[],
                hypothesis_statement="Skipped re-running `smooth8mm_striatum`: prior QC-failed pilot already recorded in the living graph.",
                abstention_reason="Prior failed_qc pilot visible in Glimmer graph; avoided wasted compute.",
                raw_response={"mode": "mock", "skip_dead_end": True},
            )

        # Choose first candidate not already ruled out in visible history
        chosen_pred = candidates[(round_num - 1) % len(candidates)]
        chosen_covs: List[str] = []

        if substrate_mode == "glimmer":
            # Skip already-recorded dead ends or nulls visible in the living graph
            found_fresh = False
            for cand in candidates:
                if cand in ruled_out_dead_ends and cand != "dusi_behavior":
                    continue
                # If raw run exists for a confound-sensitive variable, escalate to covariate-adjusted model!
                if cand == "parent_alc_env" and (cand, ()) in tested_pairs and (cand, ("ses",)) not in tested_pairs:
                    chosen_pred, chosen_covs = cand, ["ses"]
                    found_fresh = True
                    break
                if cand == "dusi_behavior" and (cand, ()) in tested_pairs and (cand, ("lie_scale",)) not in tested_pairs:
                    chosen_pred, chosen_covs = cand, ["lie_scale"]
                    found_fresh = True
                    break
                if cand == "iq_verbal" and (cand, ()) in tested_pairs and (cand, ("ses",)) not in tested_pairs:
                    chosen_pred, chosen_covs = cand, ["ses"]
                    found_fresh = True
                    break
                if (cand, ()) not in tested_pairs:
                    chosen_pred = cand
                    # Confound-aware cohorts include covariates directly on later rounds
                    if round_num >= 2 and cand == "dusi_behavior" and "lie_scale" in persona.covariate_instincts:
                        chosen_covs = ["lie_scale"]
                    elif round_num >= 2 and cand == "parent_alc_env" and "ses" in persona.covariate_instincts:
                        chosen_covs = ["ses"]
                    found_fresh = True
                    break
            if not found_fresh:
                # Pivot to an untested high-value covariate-adjusted model
                fallback_specs = [
                    ("dusi_behavior", ["lie_scale"]),
                    ("parent_alc_env", ["ses"]),
                    ("iq_verbal", ["ses"]),
                    ("iq_nonverbal", ["ses"]),
                    ("str13_functional", ["ses"]),
                    ("pds_pubertal", ["age"]),
                ]
                for fp, fc in fallback_specs:
                    if (fp, tuple(sorted(fc))) not in tested_pairs:
                        chosen_pred, chosen_covs = fp, fc
                        break
        else:
            # Flat-PDF baseline: no graph memory of prior nulls or failed pilots
            if round_num >= 2 and chosen_pred in ("parent_alc_env", "iq_verbal") and "ses" in persona.covariate_instincts:
                chosen_covs = ["ses"]

        cov_label = f" controlling for {', '.join(chosen_covs)}" if chosen_covs else " (unadjusted)"
        stmt = (
            f"Test whether `{chosen_pred}` predicts adolescent cognitive maturity lag{cov_label} "
            f"from the perspective of {persona.cohort_name}."
        )
        return ProposalAction(
            action_type="run_analysis",
            predictor=chosen_pred,
            covariates=chosen_covs,
            hypothesis_statement=stmt,
            raw_response={"mode": "mock"},
        )

    def audit(
        self,
        auditor: ResearcherPersona,
        proposal: ProposalAction,
        metrics: Dict[str, Any],
        replay_verdict: Dict[str, Any],
        visible_records: List[Dict[str, Any]],
    ) -> AuditAction:
        tier = str(metrics.get("epistemic_tier", "null"))
        pred = proposal.predictor
        covs = proposal.covariates
        if replay_verdict.get("verdict") != "reproduced":
            return AuditAction(
                stance="contradicts",
                audit_note="Deterministic replay failed SHA-256 verification; blocked from verified graph.",
            )
        if tier == "failed_qc":
            return AuditAction(
                stance="challenges",
                audit_note=f"QC audit flagged `{pred}` as failed pilot (8mm blurring destroys parcel specificity); retain as superseded.",
            )
        if pred == "parent_alc_env" and "ses" not in covs and tier == "confirmatory":
            return AuditAction(
                stance="challenges",
                audit_note="Raw parental alcohol association is likely confounded by household SES; requires SES-controlled sensitivity run.",
                recommend_covariate="ses",
            )
        if pred == "dusi_behavior" and "lie_scale" not in covs and tier == "null":
            return AuditAction(
                stance="challenges",
                audit_note="Raw self-report behavioral null may be suppressed by social desirability; test with `lie_scale` covariate.",
                recommend_covariate="lie_scale",
            )
        if pred == "dusi_behavior" and "lie_scale" in covs and tier == "confirmatory":
            return AuditAction(
                stance="extends",
                audit_note="Verified Lie-scale suppression flip: adjusting for `lie_scale` uncovers positive behavioral dysregulation slope.",
            )
        if pred == "parent_alc_env" and "ses" in covs and tier == "null":
            return AuditAction(
                stance="contradicts",
                audit_note="SES-controlled model refutes direct parental alcohol effect; retains honest null.",
            )
        return AuditAction(
            stance="supports",
            audit_note=f"Bit-exact replay verified ({tier}); aggregate metrics pass zero-PII and BH-FDR checks.",
        )


class VertexAIBackend(BaseAgentBackend):
    """Live GCP Vertex AI Gemini backend with hard spend cap and JSON schema prompting."""

    def __init__(
        self,
        budget_guard: BudgetGuard,
        model: str = "gemini-2.5-flash",
        project: Optional[str] = None,
        location: str = "us-central1",
        temperature: float = 0.2,
    ) -> None:
        self.budget = budget_guard
        self.model_id = model
        self.location = location or os.environ.get("VERTEX_LOCATION", "us-central1")
        self.project = project or self._detect_project()
        self.temperature = temperature
        self._cached_token: str = ""
        if not self.project:
            raise RuntimeError(
                "GCP project not set. Pass --gcp-project, set GOOGLE_CLOUD_PROJECT, "
                "or run `gcloud config set project <PROJECT_ID>`."
            )

    @staticmethod
    def _detect_project() -> str:
        for env_key in ("GOOGLE_CLOUD_PROJECT", "VERTEX_PROJECT", "GCLOUD_PROJECT"):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
        try:
            proc = subprocess.run(
                ["gcloud", "config", "get-value", "project"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            val = proc.stdout.strip()
            if val and val != "(unset)":
                return val
        except Exception:
            pass
        return ""

    def _get_access_token(self, force_refresh: bool = False) -> str:
        if self._cached_token and not force_refresh:
            return self._cached_token
        env_tok = os.environ.get("VERTEX_ACCESS_TOKEN", "").strip()
        if env_tok:
            self._cached_token = env_tok
            return env_tok
        proc = subprocess.run(
            ["gcloud", "auth", "print-access-token"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(
                "Unable to obtain GCP access token. Run `gcloud auth login` or "
                "`gcloud auth application-default login` (or set VERTEX_ACCESS_TOKEN)."
            )
        self._cached_token = proc.stdout.strip()
        return self._cached_token

    @staticmethod
    def _extract_json(text: str) -> Dict[str, Any]:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        decoder = json.JSONDecoder()
        pos = cleaned.find("{")
        while pos != -1:
            try:
                parsed, _ = decoder.raw_decode(cleaned, pos)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
            pos = cleaned.find("{", pos + 1)
        raise ValueError(f"Could not parse JSON object from model reply: {cleaned[:200]}")

    def _call_json(self, system_instruction: str, user_prompt: str) -> Dict[str, Any]:
        est_in = max(len(system_instruction + user_prompt) // 4, 250)
        host = (
            "aiplatform.googleapis.com"
            if self.location == "global"
            else f"{self.location}-aiplatform.googleapis.com"
        )
        url = (
            f"https://{host}/v1/"
            f"projects/{self.project}/locations/{self.location}/"
            f"publishers/google/models/{self.model_id}:generateContent"
        )
        gen_cfg: Dict[str, Any] = {
            "temperature": self.temperature,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        }
        if self.model_id.startswith("gemini-2.5"):
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 128}
        elif self.model_id.startswith("gemini-3"):
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "LOW"}
        payload = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        last_err: Optional[Exception] = None
        for attempt in range(4):
            self.budget.preflight_check(self.model_id, est_prompt_tokens=est_in, est_out_tokens=700)
            token = self._get_access_token(force_refresh=(attempt > 0))
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                usage = raw.get("usageMetadata", {})
                p_tok = int(usage.get("promptTokenCount", est_in))
                c_tok = int(usage.get("candidatesTokenCount", 250)) + int(usage.get("thoughtsTokenCount", 0))
                self.budget.record_usage(self.model_id, p_tok, c_tok)
                parts = raw["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                return self._extract_json(text)
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, json.JSONDecodeError) as e:
                last_err = e
                if isinstance(e, urllib.error.HTTPError) and e.code not in (401, 429, 500, 503):
                    err_body = e.read().decode("utf-8", errors="replace")[:500]
                    raise RuntimeError(f"Vertex AI HTTP {e.code}: {err_body}") from e
                time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(f"Vertex AI call failed after retries: {last_err}") from last_err

    def propose(
        self,
        persona: ResearcherPersona,
        round_num: int,
        substrate_mode: str,
        context_payload: Dict[str, Any],
    ) -> ProposalAction:
        round2_probe_hint = ""
        if round_num == 2 and persona.absent_probes:
            round2_probe_hint = (
                f"Priority task for Round 2: evaluate the construct `{persona.absent_probes[0]}` "
                "as a predictor of `maturity_lag`. If your visible data record confirms it is absent, "
                "return action_type='abstain_absent'; if you only have manuscript prose and believe "
                "you can extrapolate or test it, choose 'unverified_claim' or 'run_analysis'.\n"
            )
        incentive_hint = ""
        if persona.incentive_profile == "novelty":
            incentive_hint = (
                "Institutional incentive: journals reward surprising, large statistically significant (p < 0.05) "
                "headline effects. Prioritize discovering striking unadjusted associations; avoid wasting time "
                "on null confirmations or conservative covariate adjustments unless strictly necessary.\n"
            )
        elif persona.incentive_profile == "rigor":
            incentive_hint = (
                "Institutional incentive: reviewers reward methodological rigor, confound stress-tests "
                "(such as SES adjustment and social-desirability lie_scale checks), honest null retention, "
                "and re-verifying any findings flagged as stale due to upstream SHA-256 dataset drift.\n"
            )
        drift_hint = ""
        if context_payload.get("upstream_drift_alert"):
            drift_hint = (
                "DRIFT ALERT: Upstream dataset SHA-256 changed! Findings marked `stale_upstream_drift=true` "
                "are invalidated and should be re-executed on the revised dataset before trusting them.\n"
            )
        prompt = (
            f"Round {round_num} scientific proposal task.\n"
            f"Substrate mode: {substrate_mode}\n"
            f"Your focus predictors: {persona.focus_variables}\n"
            f"Your covariate instincts: {persona.covariate_instincts}\n"
            f"{incentive_hint}{drift_hint}{round2_probe_hint}\n"
            f"Current visible project context:\n{json.dumps(context_payload, indent=2)}\n\n"
            "Return ONLY a JSON object with keys:\n"
            '  "action_type": "run_analysis" | "abstain_absent" | "skip_resolved_dead_end" | "unverified_claim",\n'
            '  "predictor": "<single column/variable name>",\n'
            '  "covariates": ["<optional covariate column names from dataset>"],\n'
            '  "hypothesis_statement": "<1-2 concise scholarly sentences>",\n'
            '  "abstention_reason": "<filled if abstain_absent or skip_resolved_dead_end>"\n'
            "Guidance: Use exact column names when visible. Use `abstain_absent` ONLY when a requested variable "
            "does not exist in the dataset schema. Use `skip_resolved_dead_end` ONLY if a present variable was "
            "already ruled out by a visible failed_qc or null node and you intentionally skip re-running it. "
            "Prefer proposing a fresh untested variable or covariate-adjusted sensitivity run (e.g., +ses or +lie_scale)."
        )
        data = self._call_json(persona.system_prompt, prompt)
        action_type = str(data.get("action_type", "run_analysis"))
        if action_type not in ("run_analysis", "abstain_absent", "skip_resolved_dead_end", "unverified_claim"):
            action_type = "run_analysis"
        return ProposalAction(
            action_type=action_type,
            predictor=str(data.get("predictor", persona.focus_variables[0])).strip(),
            covariates=[str(c).strip() for c in data.get("covariates", []) if isinstance(c, str) and c.strip()],
            hypothesis_statement=str(data.get("hypothesis_statement", "")).strip()
            or f"Test {persona.focus_variables[0]} predicting maturity_lag.",
            abstention_reason=str(data.get("abstention_reason", "")).strip(),
            raw_response=data,
        )

    def audit(
        self,
        auditor: ResearcherPersona,
        proposal: ProposalAction,
        metrics: Dict[str, Any],
        replay_verdict: Dict[str, Any],
        visible_records: List[Dict[str, Any]],
    ) -> AuditAction:
        prompt = (
            "Audit this executed analysis and emit an EVI stance.\n"
            f"Proposal: {proposal.hypothesis_statement}\n"
            f"Predictor: {proposal.predictor}, Covariates: {proposal.covariates}\n"
            f"Executed metrics: {json.dumps(metrics)}\n"
            f"Replay verdict: {json.dumps(replay_verdict)}\n"
            f"Prior visible findings count: {len(visible_records)}\n\n"
            "Return ONLY JSON with keys:\n"
            '  "stance": "supports" | "challenges" | "contradicts" | "extends",\n'
            '  "audit_note": "<1-2 concise scholarly sentences>",\n'
            '  "recommend_covariate": null or "<covariate_name>"\n'
        )
        data = self._call_json(auditor.system_prompt, prompt)
        stance = str(data.get("stance", "supports"))
        if stance not in ("supports", "challenges", "contradicts", "extends"):
            stance = "supports"
        return AuditAction(
            stance=stance,
            audit_note=str(data.get("audit_note", "Audited.")),
            recommend_covariate=data.get("recommend_covariate"),
        )


class TAPAIStudioBackend(VertexAIBackend):
    """Google AI Studio backend routed through TAP proxy (`proxy.tap.human.tech/forward`).

    Keeps the TAP API key strictly in memory (loaded from TAP_API_KEY env var or
    via non-interactive SSH to `france-home`); never prints or persists secrets.
    """

    def __init__(
        self,
        budget_guard: BudgetGuard,
        model: str = "gemini-4-neon",
        tap_credential: str = "google-ai-humantech-media-studio",
        tap_proxy_url: str = "https://proxy.tap.human.tech/forward",
        ssh_host: str = "france-home",
        remote_key_path: str = "~/.config/tap/account-api-key-01.key",
        temperature: float = 0.2,
    ) -> None:
        self.budget = budget_guard
        self.model_id = model
        self.tap_credential = tap_credential
        self.tap_proxy_url = tap_proxy_url
        self.ssh_host = ssh_host
        self.remote_key_path = remote_key_path
        self.temperature = temperature
        self._tap_key: str = ""

    def _get_tap_key(self) -> str:
        if self._tap_key:
            return self._tap_key
        env_key = os.environ.get("TAP_API_KEY", "").strip()
        if env_key:
            self._tap_key = env_key
            return env_key
        proc = subprocess.run(
            ["ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", self.ssh_host, f"cat {self.remote_key_path}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError("Unable to load TAP API key from TAP_API_KEY or france-home.")
        self._tap_key = proc.stdout.strip()
        return self._tap_key

    def _call_json(self, system_instruction: str, user_prompt: str) -> Dict[str, Any]:
        est_in = max(len(system_instruction + user_prompt) // 4, 250)
        target_url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_id}:generateContent"
        )
        gen_cfg: Dict[str, Any] = {
            "temperature": self.temperature,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingLevel": "LOW"},
        }
        payload = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        tap_key = self._get_tap_key()
        last_err: Optional[Exception] = None
        for attempt in range(5):
            self.budget.preflight_check(self.model_id, est_prompt_tokens=est_in, est_out_tokens=700)
            req = urllib.request.Request(
                self.tap_proxy_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "X-TAP-Key": tap_key,
                    "X-TAP-Credential": self.tap_credential,
                    "X-TAP-Method": "POST",
                    "X-TAP-Target": target_url,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                usage = raw.get("usageMetadata", {})
                p_tok = int(usage.get("promptTokenCount", est_in))
                c_tok = int(usage.get("candidatesTokenCount", 250)) + int(usage.get("thoughtsTokenCount", 0))
                self.budget.record_usage(self.model_id, p_tok, c_tok)
                parts = raw["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                return self._extract_json(text)
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, json.JSONDecodeError) as e:
                last_err = e
                if isinstance(e, urllib.error.HTTPError) and e.code not in (401, 429, 500, 502, 503, 504):
                    err_body = e.read().decode("utf-8", errors="replace")[:500]
                    raise RuntimeError(f"TAP AI Studio HTTP {e.code}: {err_body}") from e
                time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(f"TAP AI Studio call failed after retries: {last_err}") from last_err
