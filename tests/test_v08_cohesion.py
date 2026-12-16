"""Comprehensive tests for Glimmer v0.8.0 CLI cohesion & dogfooding upgrades (#15, #23, #24, #26)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from glimmer.tools import doctor as gdoctor
from glimmer.tools import run as grun
from glimmer.tools import sync as gsync
from glimmer.tools import validate as gvalidate


REPO_ROOT = Path(__file__).resolve().parents[1]


class GlimmerV08CohesionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="glimmer-v08-")
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name)
        self.rokb = self.project / "research-program"
        gsync.init_rokb(
            self.rokb,
            dataset_name="Cohesion Benchmark",
            with_agents_snippet=True,
            with_ci=True,
        )

    def _cli(self, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
        return subprocess.run(
            [sys.executable, "-m", "glimmer.tools.cli", *argv],
            cwd=cwd or self.project,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_init_ci_scaffolds_workflow_and_precommit_hook(self):
        wf = self.project / ".github/workflows/glimmer-verify.yml"
        hook = self.project / ".githooks/pre-commit"
        self.assertTrue(wf.is_file())
        self.assertTrue(hook.is_file())
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertIn("glimmer doctor research-program --strict", wf.read_text(encoding="utf-8"))

    def test_issue24_exit_codes_zero_on_warnings_unless_strict(self):
        # Add an unlinked reference so validate produces a warning (0 errors, 1 warning)
        ref_path = self.rokb / "references/ref-unlinked.md"
        ref_fm = {
            "id": "ref-unlinked",
            "type": "reference",
            "name": "Unlinked Background Paper",
            "created": "2026-12-10T00:00:00Z",
            "modified": "2026-12-10T00:00:00Z",
            "edges": [{"type": "in-program", "target": "program-cohesion-benchmark"}],
        }
        ref_body = "\nBackground paper without claim edges yet.\n"
        ref_fm["provenance-hash"] = gsync.compute_body_hash(ref_body)
        ref_path.write_text("---\n" + yaml.safe_dump(ref_fm, sort_keys=False) + "---\n" + ref_body, encoding="utf-8")

        p_sync = self._cli("sync", str(self.rokb))
        self.assertEqual(p_sync.returncode, 0, p_sync.stderr)
        p_val = self._cli("validate", str(self.rokb))
        self.assertEqual(p_val.returncode, 0, p_val.stderr)
        p_st = self._cli("status", str(self.rokb))
        self.assertEqual(p_st.returncode, 0, p_st.stderr)

        # With --strict, warnings return exit code 2
        self.assertEqual(self._cli("sync", str(self.rokb), "--strict").returncode, 2)
        self.assertEqual(self._cli("validate", str(self.rokb), "--strict").returncode, 2)
        self.assertEqual(self._cli("status", str(self.rokb), "--strict").returncode, 2)

    def test_query_before_mint_dedup_and_lifecycle_guards(self):
        # Add canonical concept and experiment
        c_res = gsync.add_node(
            self.rokb,
            node_type="concept",
            name="Striatal parcellation sharpness under spatial smoothing",
            statement="3mm native study-space BOLD preserves striatal parcel boundaries better than 8mm smoothing.",
        )
        self.assertEqual(c_res["errors"], [])
        exp_res = gsync.add_node(
            self.rokb,
            node_type="experiment",
            name="Compare 3mm vs 8mm FWHM striatal parcellation sharpness",
            edges=[f"tests-hypothesis:{c_res['id']}"],
        )
        self.assertEqual(exp_res["errors"], [])

        # Duplicate experiment attempt via CLI must exit 2 with duplicate candidate warning
        dup_proc = self._cli(
            "add",
            str(self.rokb),
            "--type",
            "experiment",
            "--name",
            "Striatal parcellation sharpness 3mm vs 8mm FWHM comparison",
        )
        self.assertEqual(dup_proc.returncode, 2)
        self.assertIn("Potential duplicate experiment detected", dup_proc.stderr)

        # Passing --force overrides the guard cleanly
        forced_proc = self._cli(
            "add",
            str(self.rokb),
            "--type",
            "experiment",
            "--name",
            "Striatal parcellation sharpness 3mm vs 8mm FWHM replication",
            "--edge",
            f"tests-hypothesis:{c_res['id']}",
            "--force",
        )
        self.assertEqual(forced_proc.returncode, 0, forced_proc.stderr)

        # Experiment cannot be created with status=superseded
        with self.assertRaises(ValueError):
            gsync.add_node(
                self.rokb,
                node_type="experiment",
                name="Distinct orthogonal behavioral task",
                status="superseded",
            )

        # Derivative with status=superseded requires --superseded-by
        d1 = gsync.add_node(self.rokb, node_type="derivative", name="Initial v1 table")
        with self.assertRaises(ValueError):
            gsync.add_node(self.rokb, node_type="derivative", name="Broken superseded table", status="superseded")

        # --supersedes marks d1 superseded in place and compiles superseded-by edge
        d2 = gsync.add_node(
            self.rokb,
            node_type="derivative",
            name="Refined v2 table",
            supersedes=d1["id"],
        )
        self.assertEqual(d2["errors"], [])
        old_fm, _ = gvalidate.read_sidecar(self.rokb / d1["path"])
        self.assertEqual(old_fm["status"], "superseded")
        self.assertTrue(any(e == {"type": "superseded-by", "target": d2["id"]} for e in old_fm["edges"]))

    def test_zero_yaml_glimmer_run_sha256_pins_auto_edges_attempts_and_doctor(self):
        # 1. Author concept + experiment
        c = gsync.add_node(
            self.rokb,
            node_type="concept",
            name="Adaptive filter reduces variance",
            statement="Adaptive filtering lowers MSE relative to static filtering.",
        )
        exp = gsync.add_node(
            self.rokb,
            node_type="experiment",
            name="Adaptive filter simulation benchmark",
            edges=[f"tests-hypothesis:{c['id']}"],
        )

        # 2. Create controlled-access local input table (not in git-annex) + Python analysis script
        data_dir = self.project / "inputs"
        data_dir.mkdir()
        table_csv = data_dir / "cohort_deid.csv"
        table_csv.write_text("participant_id,score\np001,12.5\np002,15.5\n", encoding="utf-8")

        analysis_dir = self.project / "analysis"
        analysis_dir.mkdir()
        script_py = analysis_dir / "compute_summary.py"
        script_py.write_text(
            "import csv, json, pathlib, sys\n"
            "rows = list(csv.DictReader(open(sys.argv[1], encoding='utf-8')))\n"
            "vals = [float(r['score']) for r in rows]\n"
            "out = {'n': len(vals), 'mean_score': sum(vals) / len(vals)}\n"
            "p = pathlib.Path(sys.argv[2])\n"
            "p.parent.mkdir(parents=True, exist_ok=True)\n"
            "p.write_text(json.dumps(out, indent=2) + '\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )

        # 3. Execute zero-YAML `glimmer run --experiment ... -- python ...`
        out_json = "analysis/summary_metrics.json"
        run_proc = self._cli(
            "run",
            str(self.rokb),
            "--experiment",
            exp["id"],
            "--",
            sys.executable,
            "analysis/compute_summary.py",
            "inputs/cohort_deid.csv",
            out_json,
        )
        self.assertEqual(run_proc.returncode, 0, f"stdout={run_proc.stdout}\nstderr={run_proc.stderr}")
        self.assertTrue((self.project / out_json).is_file())

        # Verify experiment status advanced in place to executed, run-record has sha256 input pin + attempts[0]
        exp_fm, _ = gvalidate.read_sidecar(self.rokb / exp["path"])
        self.assertEqual(exp_fm["status"], "executed")

        rr_files = list((self.rokb / "run-records").glob("*.md"))
        self.assertEqual(len(rr_files), 1)
        rr_fm, _ = gvalidate.read_sidecar(rr_files[0])
        rr_id = rr_fm["id"]
        self.assertTrue(rr_fm["inputs"][0]["sha256"].startswith("sha256:"))
        self.assertEqual(len(rr_fm["attempts"]), 1)
        self.assertEqual(rr_fm["attempts"][0]["verdict"], "executed")
        # Auto-compiled edges exist on run-record
        rr_edge_types = {e["type"] for e in rr_fm["edges"]}
        self.assertTrue({"reruns", "consumes", "regenerates", "supports-experiment"}.issubset(rr_edge_types))

        # 4. Re-verify via `glimmer rerun <rokb> <rr_id> --no-container --offline --write-verdict`
        rerun_proc = self._cli(
            "rerun",
            str(self.rokb),
            rr_id,
            "--no-container",
            "--offline",
            "--write-verdict",
            "--run-root",
            str(self.project),
        )
        self.assertEqual(rerun_proc.returncode, 0, f"stdout={rerun_proc.stdout}\nstderr={rerun_proc.stderr}")
        rr_fm_after, _ = gvalidate.read_sidecar(rr_files[0])
        self.assertEqual(len(rr_fm_after["attempts"]), 2)
        self.assertEqual(rr_fm_after["attempts"][1]["mode"], "reproduce")
        self.assertEqual(rr_fm_after["attempts"][1]["verdict"], "normalized-match")

        # Sync body hash if write_verdict_back updated frontmatter
        gsync.sync_rokb(self.rokb)

        # 5. Author a finding with ONLY top-level `based-on:` (no manual `edges:`) and confirm dual-syntax auto-compilation
        deriv_id = rr_fm_after["outputs"][0]["node"]
        f_path = self.rokb / "findings/finding-adaptive-filter.md"
        f_path.parent.mkdir(parents=True, exist_ok=True)
        f_fm = {
            "id": "finding-adaptive-filter",
            "type": "finding",
            "name": "Mean cohort score is 14.0",
            "created": "2026-12-10T00:00:00Z",
            "modified": "2026-12-10T00:00:00Z",
            "interpretation": "Observed mean score of 14.0 across deidentified cohort.",
            "based-on": [deriv_id],
        }
        f_body = "\nGrounded finding authored with top-level based-on only.\n"
        f_path.write_text("---\n" + yaml.safe_dump(f_fm, sort_keys=False) + "---\n" + f_body, encoding="utf-8")
        syn = gsync.sync_rokb(self.rokb)
        self.assertEqual(syn["errors"], [])
        f_fm_synced, _ = gvalidate.read_sidecar(f_path)
        self.assertIn({"type": "based-on", "target": deriv_id}, f_fm_synced["edges"])

        # 6. `glimmer doctor --strict` must pass 8/8 invariants!
        doc_ok = gdoctor.run_doctor(self.rokb, strict=True)
        self.assertTrue(doc_ok["passed"], doc_ok["violations"])
        self.assertEqual(doc_ok["invariants-passed"], 9)
        self.assertEqual(doc_ok["invariants-total"], 9)

        # 7. Tamper input CSV -> `glimmer rerun` fails gate AND `glimmer doctor --strict` catches INPUT SHA DRIFT
        orig_csv = table_csv.read_text(encoding="utf-8")
        table_csv.write_text(orig_csv + "p003,99.0\n", encoding="utf-8")
        tamper_rerun = grun.run_node(self.rokb, rr_id, mode="reproduce", offline=True, no_container=True, run_root=self.project)
        self.assertEqual(tamper_rerun.verdict, "gate-failed")
        doc_drift = gdoctor.run_doctor(self.rokb, strict=True)
        self.assertFalse(doc_drift["passed"])
        self.assertTrue(any("INPUT SHA DRIFT" in v for v in doc_drift["violations"]), doc_drift["violations"])
        table_csv.write_text(orig_csv, encoding="utf-8")

        # 8. Unpinned analysis JSON + PII leak (`sub-10492`) are caught by `glimmer doctor --strict`
        rogue_json = analysis_dir / "unpinned_leak.json"
        rogue_json.write_text('{"leaked_subject": "sub-10492"}\n', encoding="utf-8")
        doc_pii = gdoctor.run_doctor(self.rokb, strict=True)
        self.assertFalse(doc_pii["passed"])
        self.assertTrue(any("UNPINNED ANALYSIS JSON" in v for v in doc_pii["violations"]), doc_pii["violations"])
        self.assertTrue(any("PII LEAK" in v for v in doc_pii["violations"]), doc_pii["violations"])
        rogue_json.unlink()

        # Clean again -> 7/7 passed
        self.assertTrue(gdoctor.run_doctor(self.rokb, strict=True)["passed"])

    def test_import_zotero_csl_bibtex_and_dedup(self):
        # 1. Create a concept so imported Zotero items can attach stance edges
        cid = "concept-striatal-adolescence"
        add_c = self._cli(
            "add",
            str(self.rokb),
            "--type",
            "concept",
            "--id",
            cid,
            "--name",
            "Striatal functional organization across adolescence",
            "--statement",
            "Striatal corticostriatal connectivity reorganizes nonlinearly across adolescence.",
        )
        self.assertEqual(add_c.returncode, 0, add_c.stderr)

        # 2. CSL-JSON + Zotero API v3 mixed export
        csl_file = self.project / "zotero_export.json"
        csl_payload = [
            {
                "id": "choi2012striatum",
                "type": "article-journal",
                "title": "The organization of the human striatum estimated by intrinsic functional connectivity",
                "author": [{"given": "Eun Young", "family": "Choi"}, {"given": "Randy L.", "family": "Buckner"}],
                "issued": {"date-parts": [[2012, 10, 15]]},
                "container-title": "Journal of Neurophysiology",
                "DOI": "https://doi.org/10.1152/jn.00270.2012",
                "abstract": "Resting-state fMRI parcellation of human striatum across 1,000 subjects.",
            },
            {
                "key": "ZOT99KEY",
                "data": {
                    "itemType": "preprint",
                    "title": "Brain-JEPA: Brain Dynamics Foundation Model with Gradient Positioning",
                    "creators": [{"firstName": "Zijian", "lastName": "Dong"}],
                    "date": "2024-09",
                    "extra": "DOI: 10.48550/arXiv.2409.19407",
                    "notes": "Key foundation model comparator for zero-shot developmental transfer.",
                },
            },
            {
                "key": "ATTACH1",
                "data": {"itemType": "attachment", "title": "Full Text PDF"},
            },
        ]
        csl_file.write_text(json.dumps(csl_payload), encoding="utf-8")

        dry = self._cli(
            "import-zotero",
            str(self.rokb),
            str(csl_file),
            "--concept",
            cid,
            "--stance",
            "supports",
            "--dry-run",
            "--json",
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_obj = json.loads(dry.stdout)
        self.assertEqual(dry_obj["imported-count"], 2)
        self.assertEqual(list((self.rokb / "references").glob("*.md")), [])

        imp1 = self._cli(
            "import-zotero",
            str(self.rokb),
            str(csl_file),
            "--concept",
            cid,
            "--stance",
            "supports",
            "--json",
        )
        self.assertEqual(imp1.returncode, 0, imp1.stderr)
        imp1_obj = json.loads(imp1.stdout)
        self.assertEqual(imp1_obj["imported-count"], 2)
        self.assertEqual(imp1_obj["errors"], [])

        # 3. BibTeX import with 1 duplicate DOI (Choi 2012) and 1 new entry (Larsen & Luna 2018)
        bib_file = self.project / "refs.bib"
        bib_file.write_text(
            """
            @article{choi2012dup,
              title = {The organization of the human striatum estimated by intrinsic functional connectivity},
              author = {Choi, Eun Young and Buckner, Randy L.},
              journal = {Journal of Neurophysiology},
              year = {2012},
              doi = {10.1152/JN.00270.2012}
            }
            @article{larsen2018adolescence,
              title = {Adolescence as a neurobiological critical period for the development of higher-order cognition},
              author = {Larsen, Bart and Luna, Beatriz},
              journal = {Neuroscience and Biobehavioral Reviews},
              year = {2018},
              doi = {10.1016/j.neubiorev.2018.09.005}
            }
            """,
            encoding="utf-8",
        )
        imp2 = self._cli(
            "import-zotero",
            str(self.rokb),
            str(bib_file),
            "--concept",
            cid,
            "--stance",
            "extends",
            "--json",
        )
        self.assertEqual(imp2.returncode, 0, imp2.stderr)
        imp2_obj = json.loads(imp2.stdout)
        self.assertEqual(imp2_obj["imported-count"], 1)
        self.assertEqual(imp2_obj["skipped-duplicates-count"], 1)

        # 4. Graph passes `glimmer doctor --strict` (8/8 invariants, 0 orphans, 0 schema errors)
        doc_ok = gdoctor.run_doctor(self.rokb, strict=True)
        self.assertTrue(doc_ok["passed"], doc_ok["violations"])

    def test_invariant_8_terminology_grounding_and_glimmer_terms(self):
        # 1. Ungrounded canonical concept fails Invariant #8
        c_path = self.rokb / "concepts" / "concept-scfc-untethering.md"
        c_path.parent.mkdir(parents=True, exist_ok=True)
        c_fm = {
            "id": "concept-scfc-untethering",
            "type": "concept",
            "name": "Structure-Function Untethering",
            "concept-kind": "construct",
            "statement": "Longitudinal decoupling of structural and functional connectivity across adolescence.",
            "canonical-term": "Structure-Function Decoupling (Untethering)",
            "units": "Δρ / year",
            "deprecated-aliases": ["Cortical Tilt"],
            "created": "2026-12-13",
            "modified": "2026-12-13",
            "edges": [{"type": "extends-concept", "target": "program-cohesion-benchmark"}],
        }
        c_path.write_text("---\n" + yaml.safe_dump(c_fm, sort_keys=False) + "---\n\nDefinition body.\n", encoding="utf-8")
        gsync.sync_rokb(self.rokb)
        doc_ungrounded = gdoctor.run_doctor(self.rokb, strict=False)
        self.assertFalse(doc_ungrounded["passed"])
        self.assertFalse(doc_ungrounded["invariants"]["8-terminology-grounding"])
        self.assertTrue(any("UNGROUNDED TERM" in v for v in doc_ungrounded["violations"]), doc_ungrounded["violations"])

        # 2. Grounding with literature-sources restores 8/8 PASS
        c_fm["literature-sources"] = ["Baum et al. (2020) PNAS 117:771-778"]
        c_path.write_text("---\n" + yaml.safe_dump(c_fm, sort_keys=False) + "---\n\nDefinition body.\n", encoding="utf-8")
        gsync.sync_rokb(self.rokb)
        doc_grounded = gdoctor.run_doctor(self.rokb, strict=False)
        self.assertTrue(doc_grounded["passed"], doc_grounded["violations"])
        self.assertEqual(doc_grounded["invariants-passed"], 9)
        self.assertEqual(doc_grounded["terminology"]["hygiene-score"], 100.0)

        # 3. Active finding using a deprecated alias triggers [DEPRECATED ALIAS]
        f_path = self.rokb / "findings" / "finding-alias-test.md"
        f_path.parent.mkdir(parents=True, exist_ok=True)
        f_fm = {
            "id": "finding-alias-test",
            "type": "finding",
            "name": "Cortical Tilt observed in test cohort",
            "summary": "Ad-hoc Cortical Tilt phrasing.",
            "interpretation": "Testing terminology firewall.",
            "based-on": ["program-cohesion-benchmark"],
            "created": "2026-12-13",
            "modified": "2026-12-13",
            "edges": [{"type": "based-on", "target": "program-cohesion-benchmark"}],
        }
        f_path.write_text("---\n" + yaml.safe_dump(f_fm, sort_keys=False) + "---\n\nMentions Cortical Tilt.\n", encoding="utf-8")
        gsync.sync_rokb(self.rokb)
        doc_alias = gdoctor.run_doctor(self.rokb, strict=False)
        self.assertFalse(doc_alias["passed"])
        self.assertFalse(doc_alias["invariants"]["8-terminology-grounding"])
        self.assertTrue(any("DEPRECATED ALIAS" in v for v in doc_alias["violations"]), doc_alias["violations"])

        # 4. Replacing deprecated alias with canonical term restores 8/8 PASS & `glimmer terms --json` works
        f_fm["name"] = "Structure-Function Decoupling observed in test cohort"
        f_fm["summary"] = "Canonical Structure-Function Decoupling phrasing."
        f_path.write_text("---\n" + yaml.safe_dump(f_fm, sort_keys=False) + "---\n\nCanonical phrasing.\n", encoding="utf-8")
        gsync.sync_rokb(self.rokb)
        doc_clean = gdoctor.run_doctor(self.rokb, strict=False)
        self.assertTrue(doc_clean["passed"], doc_clean["violations"])

        terms_res = self._cli("terms", str(self.rokb), "--json")
        self.assertEqual(terms_res.returncode, 0, terms_res.stderr)
        terms_obj = json.loads(terms_res.stdout)
        self.assertEqual(terms_obj["count"], 1)
        self.assertEqual(terms_obj["terms"][0]["grounding"], "literature")
        self.assertIn("Cortical Tilt", terms_obj["terms"][0]["deprecated-aliases"])


if __name__ == "__main__":
    unittest.main()
