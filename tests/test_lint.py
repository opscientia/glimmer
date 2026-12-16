#!/usr/bin/env python3
"""Unit tests for RFC-009 (`glimmer lint`, `glimmer verify`, `glimmer impact`)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
import yaml

from glimmer.tools.lint import (
    _load_graph,
    compute_effective_hashes,
    compute_impact,
    lint_publication,
    main_impact,
    main_lint,
    preflight_hypothesis,
    profile_tabular_dataset,
    stamp_verification,
)


def _write_node(root: Path, subdir: str, nid: str, fm: dict, body: str = "") -> Path:
    d = root / subdir
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{nid}.md"
    fm_full = {"id": nid, "created": "2026-12-14", "modified": "2026-12-14", **fm}
    text = f"---\n{yaml.safe_dump(fm_full, sort_keys=False, allow_unicode=True).strip()}\n---\n\n{body}\n"
    p.write_text(text, encoding="utf-8")
    return p


class TestWrittenArtifactLint(unittest.TestCase):
    def _seed_rokb(self, root: Path) -> None:
        _write_node(root, "personas", "persona-shady", {
            "type": "persona", "name": "Shady El Damaty", "persona-kind": "researcher",
        }, "Lead investigator.")
        _write_node(root, "personas", "persona-amelia", {
            "type": "persona", "name": "Amelia Solon", "persona-kind": "collaborator",
        }, "Collaborator.")
        _write_node(root, "references", "ref-tian-2020", {
            "type": "reference", "name": "Tian 2020", "citekey": "Tian2020",
            "authors": ["Tian Y"], "year": 2020, "title": "Subcortex", "venue": "Nat Neurosci",
            "doi": "10.1038/s41593-020-00711-6",
        })
        _write_node(root, "references", "ref-dong-2025", {
            "type": "reference", "name": "Dong 2025", "citekey": "Dong2025",
            "authors": ["Dong Z"], "year": 2025, "title": "Brain-Harmony", "venue": "NeurIPS",
            "doi": "10.48550/arXiv.2501.00000",
        })
        _write_node(root, "concepts", "concept-striatum", {
            "type": "concept", "name": "Direct striatocortical connectivity",
            "deprecated-aliases": ["Georgetown ADS"],
            "scope-guards": [{
                "id": "sg-no-loops",
                "pattern": r"\bloops?\b",
                "reason": "Only direct striatocortical connectivity is measured; use networks.",
            }],
        })
        _write_node(root, "derivatives", "deriv-hardi", {
            "type": "derivative", "name": "ADS W4 HARDI", "provenance-mode": "deterministic",
            "visibility": "public",
            "canonical-metrics": {"str13_r2_pct": 5.14, "tian20_r2_pct": 3.98, "dz_str13": 2.05},
        })
        _write_node(root, "derivatives", "deriv-nicap", {
            "type": "derivative", "name": "NICAP External", "provenance-mode": "deterministic",
            "visibility": "local-private",
            "canonical-metrics": {"procrustes_r": 0.79},
        })
        _write_node(root, "findings", "finding-harmony", {
            "type": "finding", "name": "Harmony denoising",
            "interpretation": "Improves HARDI SC-FC; split-half stability is null.",
            "based-on": ["deriv-hardi"],
            "canonical-metrics": {"harmony_dz": 0.82, "ub_dz": 0.79},
            "null-or-negative-claims": [{
                "id": "null-splithalf",
                "pattern": r"improv\w*\s+split-half\s+stability",
                "reason": "Split-half stability was null (p=0.769).",
            }],
            "attestations": [{"persona": "persona-amelia", "role": "verified", "at": "2026-12-13", "target-hash": "x"}],
        })

    def test_drifted_vs_clean_and_verify_flow(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_rokb(root)
            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)

            # 1. Drifted draft should fail on multiple dimensions
            _write_node(root, "publications", "pub-abs2", {
                "type": "publication", "name": "OHBM Abs2", "pub-status": "draft",
                "artifact-kind": "abstract", "visibility": "public",
                "produced-by": "agent-antigravity",
                "upstream-pins": [
                    {"id": "concept-striatum", "effective-hash": eff["concept-striatum"]},
                    {"id": "finding-harmony", "effective-hash": eff["finding-harmony"]},
                    {"id": "deriv-hardi", "effective-hash": eff["deriv-hardi"]},
                ],
                "references": ["ref-tian-2020", "ref-dong-2025"],
            }, (
                "In Georgetown ADS, limbic loops improved split-half stability². "
                "HARDI reached 5.99% vs. 3.98% (dz=+2.05)¹."
            ))
            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)
            issues = lint_publication("pub-abs2", nodes, eff)
            codes = {i.code for i in issues}
            self.assertIn("MISSING_ATTESTATION", codes)
            self.assertIn("DEPRECATED_ALIAS", codes)
            self.assertIn("COHESION_SCOPE_OR_NULL_CONFLICT", codes)
            self.assertIn("UNGROUNDED_OR_DRIFTED_NUMBER", codes)
            self.assertIn("CITATION_ORDER_ERROR", codes)

            # 2. Clean draft + human `stamp_verification` should PASS cleanly (0 FAIL, 0 WARN)
            _write_node(root, "publications", "pub-abs2", {
                "type": "publication", "name": "OHBM Abs2", "pub-status": "draft",
                "artifact-kind": "abstract", "visibility": "public",
                "upstream-pins": [
                    {"id": "concept-striatum", "effective-hash": eff["concept-striatum"]},
                    {"id": "finding-harmony", "effective-hash": eff["finding-harmony"]},
                    {"id": "deriv-hardi", "effective-hash": eff["deriv-hardi"]},
                ],
                "references": ["ref-tian-2020", "ref-dong-2025"],
            }, "Corticostriatal networks¹ achieved 5.14% vs. 3.98% R² (dz=+2.05) and Brain-Harmony² gave dz=+0.82.")
            stamp_verification(root, "pub-abs2", "persona-shady", scope="full")

            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)
            clean_issues = lint_publication("pub-abs2", nodes, eff)
            self.assertEqual(clean_issues, [])

            # 3. Metric-family separation: r=0.82 must NOT match harmony_dz=0.82!
            _write_node(root, "publications", "pub-swap", {
                "type": "publication", "name": "Metric Swap", "pub-status": "draft",
                "upstream-pins": [{"id": "finding-harmony", "effective-hash": eff["finding-harmony"]}],
            }, "Correlations reached r=0.82.")
            stamp_verification(root, "pub-swap", "persona-shady")
            nodes, _ = _load_graph(root)
            swap_issues = lint_publication("pub-swap", nodes, compute_effective_hashes(nodes))
            self.assertTrue(any(i.code == "UNGROUNDED_OR_DRIFTED_NUMBER" for i in swap_issues))

    def test_transitive_merkle_staleness_and_frozen_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_rokb(root)
            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)

            # Pin ONLY finding-harmony (1 hop away from deriv-hardi!)
            _write_node(root, "publications", "pub-live", {
                "type": "publication", "name": "Live Draft", "pub-status": "draft",
                "upstream-pins": [{"id": "finding-harmony", "effective-hash": eff["finding-harmony"]}],
            }, "Denoising dz=+0.82.")
            stamp_verification(root, "pub-live", "persona-shady")

            _write_node(root, "publications", "pub-frozen", {
                "type": "publication", "name": "Submitted PDF", "pub-status": "submitted",
                "upstream-pins": [{"id": "finding-harmony", "effective-hash": eff["finding-harmony"]}],
                "external-artifacts": [{"kind": "submitted-pdf", "path": "abs.pdf", "sha256": "abc"}],
            }, "Denoising dz=+0.82.")
            stamp_verification(root, "pub-frozen", "persona-shady")

            # Mutate 2-hop ancestor `deriv-hardi` without editing `finding-harmony`!
            _write_node(root, "derivatives", "deriv-hardi", {
                "type": "derivative", "name": "ADS W4 HARDI", "provenance-mode": "deterministic",
                "visibility": "public",
                "canonical-metrics": {"str13_r2_pct": 5.55, "tian20_r2_pct": 3.98, "dz_str13": 2.20},
            })
            nodes, _ = _load_graph(root)
            eff2 = compute_effective_hashes(nodes)
            self.assertNotEqual(eff["finding-harmony"], eff2["finding-harmony"])

            live_issues = lint_publication("pub-live", nodes, eff2)
            self.assertTrue(any(i.severity == "FAIL" and i.code == "STALE_UPSTREAM" for i in live_issues))

            frozen_issues = lint_publication("pub-frozen", nodes, eff2)
            self.assertTrue(any(i.severity == "INFO" and i.code == "NEWER_EVIDENCE_AVAILABLE" for i in frozen_issues))
            self.assertFalse(any(i.severity == "FAIL" for i in frozen_issues))

    def test_elected_challenge_and_expiry_and_firewall_and_impact(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_rokb(root)
            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)

            # Elected challenge passes with NOTICE while target-hash matches
            _write_node(root, "publications", "pub-chal", {
                "type": "publication", "name": "Elected Dissent", "pub-status": "draft",
                "upstream-pins": [{"id": "concept-striatum", "effective-hash": eff["concept-striatum"]}],
                "elected-challenges": [{
                    "target": "concept-striatum",
                    "target-hash": eff["concept-striatum"],
                    "rule": "sg-no-loops",
                    "kind": "scope-exception",
                    "rationale": "Citing classic Alexander/DeLong taxonomy in background.",
                    "elected-by": "persona-shady",
                    "elected-at": "2026-12-14",
                }],
            }, "Classic CSTC loops frame the background.")
            stamp_verification(root, "pub-chal", "persona-shady")
            nodes, _ = _load_graph(root)
            issues = lint_publication("pub-chal", nodes, compute_effective_hashes(nodes))
            self.assertEqual([i.code for i in issues], ["ELECTED_CHALLENGE"])
            self.assertEqual(issues[0].severity, "NOTICE")

            # Firewall breach: public publication pinning local-private NICAP
            _write_node(root, "publications", "pub-leak", {
                "type": "publication", "name": "Public Paper", "pub-status": "draft",
                "visibility": "public",
                "upstream-pins": [{"id": "deriv-nicap", "effective-hash": eff["deriv-nicap"]}],
            }, "External r=0.79.")
            stamp_verification(root, "pub-leak", "persona-shady")
            nodes, _ = _load_graph(root)
            leak_issues = lint_publication("pub-leak", nodes, compute_effective_hashes(nodes))
            self.assertTrue(any(i.code == "FIREWALL_VIOLATION" for i in leak_issues))

            # Impact blast-radius from deriv-hardi -> finding-harmony (1 hop) -> pub-live? Let's test finding-harmony -> pub-chal not linked, deriv-hardi -> finding-harmony
            imp = compute_impact(root, "deriv-hardi")
            self.assertIn("finding-harmony", [n["id"] for n in imp["impacted_nodes"]])
            self.assertIn("persona-amelia", imp["notify_personas"])

            # CLI exit codes check
            self.assertEqual(main_lint([str(root), "pub-chal"]), 0)
            self.assertEqual(main_lint([str(root), "pub-leak"]), 1)
            self.assertEqual(main_impact([str(root), "deriv-hardi", "--json"]), 0)

    def test_v091_hardening_guards_schema_failclosed_and_qc_shortcut(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_rokb(root)

            # 1. Tabular profiler catches all-NaN and constant columns automatically
            csv_p = root / "sample.csv"
            csv_p.write_text(
                "Age,fc_salience,fc_motor_empty,const_col,t1w_snr_gm\n"
                + "\n".join(f"{5 + i},{0.1 * i:.2f},,1,{12.0 - 0.1 * i:.2f}" for i in range(15))
                + "\n",
                encoding="utf-8",
            )
            prof = profile_tabular_dataset(csv_p)
            self.assertIn("fc_motor_empty", prof["degenerate_columns"])
            self.assertIn("const_col", prof["degenerate_columns"])
            self.assertIn("fc_salience", prof["usable_columns"])

            _write_node(root, "datasets", "dataset-ds", {
                "type": "dataset", "name": "Sample Cohort",
                "column-stats": prof["column_stats"],
                "degenerate-columns": prof["degenerate_columns"],
            })
            _write_node(root, "concepts", "concept-qc-guard", {
                "type": "concept", "name": "QC & Confound Guard",
                "statement": "QC metrics are covariates only, not biological discovery targets.",
                "covariate-only-variables": ["t1w_snr_gm", "fd_mean"],
                "required-covariates": ["fd_mean", "Scanner"],
            })

            # Preflight catches empty col, QC shortcut, and missing covariates BEFORE execution
            pf_empty = preflight_hypothesis(root, "fc_motor_empty", "Age", ["fd_mean", "Scanner"])
            self.assertTrue(any(i.code == "DEGENERATE_COLUMN_USED" for i in pf_empty))

            pf_qc = preflight_hypothesis(root, "t1w_snr_gm", "Age", ["fd_mean", "Scanner"])
            self.assertTrue(any(i.code == "CONSTRUCT_QC_SHORTCUT" for i in pf_qc))

            pf_cov = preflight_hypothesis(root, "fc_salience", "Age", ["fd_mean"])
            self.assertTrue(any(i.code == "MISSING_REQUIRED_COVARIATE" for i in pf_cov))

            pf_ok = preflight_hypothesis(root, "fc_salience", "Age", ["fd_mean", "Scanner"])
            self.assertEqual(pf_ok, [])

            # 2. Fail-closed execution gate & construct shortcut lint on publication
            _write_node(root, "derivatives", "deriv-crashed", {
                "type": "derivative", "name": "Crashed Run", "provenance-mode": "deterministic",
                "execution-status": "failed", "exit-code": 1,
                "tested-variables": ["fc_motor_empty", "Age"],
            })
            _write_node(root, "derivatives", "deriv-qc-hack", {
                "type": "derivative", "name": "SNR Hack", "provenance-mode": "deterministic",
                "execution-status": "ok", "exit-code": 0,
                "tested-variables": ["t1w_snr_gm", "Age"],
                "canonical-metrics": {"effect_r": -0.725},
            })
            nodes, _ = _load_graph(root)
            eff = compute_effective_hashes(nodes)
            _write_node(root, "publications", "pub-bad-run", {
                "type": "publication", "name": "Unguarded Draft", "pub-status": "draft",
                "upstream-pins": [
                    {"id": "concept-qc-guard", "effective-hash": eff["concept-qc-guard"]},
                    {"id": "deriv-crashed", "effective-hash": eff["deriv-crashed"]},
                    {"id": "deriv-qc-hack", "effective-hash": eff["deriv-qc-hack"]},
                ],
            }, "Found r = -0.73.")
            stamp_verification(root, "pub-bad-run", "persona-shady")
            nodes, _ = _load_graph(root)
            bad_issues = lint_publication("pub-bad-run", nodes, compute_effective_hashes(nodes))
            codes = {i.code for i in bad_issues if i.severity == "FAIL"}
            self.assertIn("EXECUTION_FAILED_UNBLOCKED", codes)
            self.assertIn("DEGENERATE_COLUMN_USED", codes)
            self.assertIn("CONSTRUCT_QC_SHORTCUT", codes)


if __name__ == "__main__":
    unittest.main()
