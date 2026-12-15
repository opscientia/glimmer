"""Unit tests for 2-tier `type: review`, `glimmer prereg`, and `glimmer doctor` Invariant #9."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import yaml

from glimmer.tools.doctor import run_doctor
from glimmer.tools.prereg import compute_prereg_bundle, main as main_prereg, write_prereg_to_sidecar
from glimmer.tools.sync import init_rokb, sync_rokb


def _write(rokb: Path, subdir: str, nid: str, fm: dict, body: str = "Body.\n") -> Path:
    d = rokb / subdir
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{nid}.md"
    full_fm = {"id": nid, "created": "2026-12-15", "modified": "2026-12-15", **fm}
    p.write_text("---\n" + yaml.safe_dump(full_fm, sort_keys=False).strip() + "\n---\n\n" + body, encoding="utf-8")
    return p


class TestReviewAndPrereg(unittest.TestCase):
    def _seed_graph(self, root: Path) -> Path:
        rokb = root / "research-program"
        init_rokb(rokb, dataset_name="review-gate-test")
        _write(rokb, "experiments", "exp-abide-lso", {
            "type": "experiment",
            "name": "ABIDE I 20-Site LSO-CV Benchmark",
            "status": "planned",
            "edges": [{"type": "in-program", "target": "program-review-gate-test"}],
        }, "Pre-registered 20-site leave-site-out cross-validation.\n")
        _write(rokb, "derivatives", "deriv-abide-scores", {
            "type": "derivative",
            "name": "ABIDE LSO-CV Scores",
            "provenance-mode": "deterministic",
            "experiment": "exp-abide-lso",
        })
        _write(rokb, "findings", "finding-abide-claim", {
            "type": "finding",
            "name": "FM beats FC on ABIDE",
            "status": "supported",
            "interpretation": "Claimed FM lift over FC.",
            "based-on": ["deriv-abide-scores"],
            "edges": [{"type": "supports-experiment", "target": "exp-abide-lso"}],
        })
        return rokb

    def test_prereg_digest_and_write_and_json_cli(self):
        with tempfile.TemporaryDirectory() as td:
            rokb = self._seed_graph(Path(td))
            _write(rokb, "reviews", "review-blind-opus", {
                "type": "review",
                "name": "Blind Opus Pre-Registration Review",
                "review-mode": "blind",
                "adjudication": "open",
                "reviewers": ["claude-opus", "codex-gpt6"],
                "prompt-sha256": "sha256:" + ("a" * 64),
                "required-controls": ["Nested site-grouped CV", "Site-only baseline AUC"],
                "gating": True,
                "edges": [
                    {"type": "requires-control", "target": "exp-abide-lso"},
                    {"type": "challenges", "target": "finding-abide-claim"},
                ],
            })
            sync_rokb(rokb)

            b1 = compute_prereg_bundle(rokb, "exp-abide-lso")
            b2 = compute_prereg_bundle(rokb, "exp-abide-lso")
            self.assertEqual(b1["prereg-sha256"], b2["prereg-sha256"])
            self.assertEqual(b1["linked-reviews-count"], 1)
            self.assertEqual(len(b1["required-controls"]), 2)
            self.assertIn("git tag -s prereg-exp-abide-lso-", b1["git-tag-command"])

            write_prereg_to_sidecar(rokb, b1, commit_ref="https://osf.io/example")
            # Re-computing digest after writing prereg fields stays deterministic!
            b3 = compute_prereg_bundle(rokb, "exp-abide-lso")
            self.assertEqual(b1["prereg-sha256"], b3["prereg-sha256"])

            # CLI exit code 0
            self.assertEqual(main_prereg([str(rokb), "exp-abide-lso", "--json"]), 0)

    def test_doctor_invariant9_gating_advisory_strict_and_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            rokb = self._seed_graph(Path(td))
            # Open gating blind review challenges a `status: supported` finding
            _write(rokb, "reviews", "review-adversarial-01", {
                "type": "review",
                "name": "Adversarial LSO Control Check",
                "review-mode": "blind",
                "adjudication": "open",
                "required-controls": ["Check scanner-site leakage"],
                "gating": True,
                "impact-outcome": "pending",
                "edges": [{"type": "challenges", "target": "finding-abide-claim"}],
            })
            # Non-gating open community comment must NOT block promotion
            _write(rokb, "reviews", "review-community-comment", {
                "type": "review",
                "name": "Community Suggestion",
                "review-mode": "community",
                "adjudication": "open",
                "gating": False,
                "edges": [{"type": "challenges", "target": "finding-abide-claim"}],
            })
            sync_rokb(rokb)

            # Default mode: advisory only (passes 9/9)
            doc_adv = run_doctor(rokb, strict=False)
            self.assertTrue(doc_adv["passed"], doc_adv["violations"])
            self.assertEqual(doc_adv["invariants-passed"], 9)
            self.assertEqual(doc_adv["reviews"]["open-gating"], 1)
            self.assertTrue(any("UNRESOLVED REVIEW CHALLENGE" in a for a in doc_adv["advisories"]))

            # Strict mode: hard FAIL on Invariant #9!
            doc_strict = run_doctor(rokb, strict=True)
            self.assertFalse(doc_strict["passed"])
            self.assertFalse(doc_strict["invariants"]["9-adversarial-review-gate"])
            self.assertTrue(any("UNRESOLVED REVIEW CHALLENGE" in v for v in doc_strict["violations"]))

            # Resolution path 1: an executed run-record with `resolves-review` clears the gate
            _write(rokb, "methods", "method-site-ctrl", {
                "type": "method", "name": "Site Control Check", "tool": "python", "version": "3.12",
            })
            _write(rokb, "run-records", "run-site-ctrl-01", {
                "type": "run-record",
                "name": "Executed Site Control",
                "method": "method-site-ctrl",
                "command": "python check_site.py",
                "provenance-mode": "deterministic",
                "status": "executed",
                "inputs": [],
                "outputs": [],
                "edges": [
                    {"type": "reruns", "target": "method-site-ctrl"},
                    {"type": "resolves-review", "target": "review-adversarial-01"},
                ],
            })
            sync_rokb(rokb)
            doc_resolved_run = run_doctor(rokb, strict=True)
            self.assertTrue(doc_resolved_run["invariants"]["9-adversarial-review-gate"], doc_resolved_run["violations"])

            # Resolution path 2: marking adjudication=addressed + impact-outcome=falsified-claim increments falsifications-logged
            _write(rokb, "reviews", "review-adversarial-01", {
                "type": "review",
                "name": "Adversarial LSO Control Check",
                "review-mode": "blind",
                "adjudication": "addressed",
                "required-controls": ["Check scanner-site leakage"],
                "gating": True,
                "impact-outcome": "falsified-claim",
                "edges": [{"type": "challenges", "target": "finding-abide-claim"}],
            })
            sync_rokb(rokb)
            doc_final = run_doctor(rokb, strict=True)
            self.assertEqual(doc_final["reviews"]["addressed"], 1)
            self.assertEqual(doc_final["reviews"]["falsifications-logged"], 1)
            self.assertTrue(doc_final["invariants"]["9-adversarial-review-gate"])


if __name__ == "__main__":
    unittest.main()
