r"""Contract, schema-version, and documentation drift checks for Glimmer Core.

Prevents silent divergence across:
  1. `glimmer/schema/glimmer-version`, `pyproject.toml`, `CITATION.cff`,
     `glimmer/schema/frontmatter.yaml`, `glimmer/schema/schema.md`,
     `glimmer/tools/run.py` (`RUNNER_VERSION`), `glimmer/tools/audit.py`, and
     `glimmer/tools/importers.py`.
  2. Entity coverage between `frontmatter.yaml` (`_common.required.type`) and
     `schema.md` (`type:` summary + `### \`<entity>\`` sections).
  3. Disambiguated container/code provenance coordinates on `method` and `run-record`.
  4. Documentation link integrity in `README.md` and honesty around `_planned` CLI stubs.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

from glimmer.tools import audit, cli, importers, run as runner

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestContractAndVersionDrift(unittest.TestCase):
    def test_all_version_sources_match_glimmer_version(self) -> None:
        canonical = (REPO_ROOT / "glimmer" / "schema" / "glimmer-version").read_text(encoding="utf-8").strip()
        self.assertRegex(canonical, r"^\d+\.\d+\.\d+$")

        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        m_py = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, flags=re.M)
        self.assertIsNotNone(m_py, "Missing version in pyproject.toml")
        self.assertEqual(m_py.group(1), canonical, "pyproject.toml version drifted from glimmer-version")

        citation = (REPO_ROOT / "CITATION.cff").read_text(encoding="utf-8")
        m_cit = re.search(r'^version:\s*"([^"]+)"', citation, flags=re.M)
        self.assertIsNotNone(m_cit, "Missing version in CITATION.cff")
        self.assertEqual(m_cit.group(1), canonical, "CITATION.cff version drifted from glimmer-version")

        frontmatter = yaml.safe_load((REPO_ROOT / "glimmer" / "schema" / "frontmatter.yaml").read_text(encoding="utf-8"))
        self.assertEqual(
            str(frontmatter.get("schema-version")),
            canonical,
            "frontmatter.yaml schema-version drifted from glimmer-version",
        )

        schema_md = (REPO_ROOT / "glimmer" / "schema" / "schema.md").read_text(encoding="utf-8")
        first_line = schema_md.splitlines()[0].strip()
        self.assertEqual(
            first_line,
            f"# Glimmer Schema (v{canonical})",
            "schema.md title version drifted from glimmer-version",
        )

        self.assertEqual(
            runner.RUNNER_VERSION,
            f"glimmer-run {canonical}",
            "RUNNER_VERSION in glimmer/tools/run.py drifted from glimmer-version",
        )
        self.assertIn(f"glimmer-rokb/{canonical}", audit.USER_AGENT)
        self.assertIn(f"glimmer-rokb/{canonical}", importers.USER_AGENT)

    def test_all_core_entity_types_documented_in_frontmatter_and_schema_md(self) -> None:
        frontmatter = yaml.safe_load((REPO_ROOT / "glimmer" / "schema" / "frontmatter.yaml").read_text(encoding="utf-8"))
        raw_enum = frontmatter["_common"]["required"]["type"]
        m = re.fullmatch(r"<enum:\{([^}]+)\}>", raw_enum.strip())
        self.assertIsNotNone(m, f"Unexpected _common.required.type enum syntax: {raw_enum}")
        entity_types = [t.strip() for t in m.group(1).split(",") if t.strip()]
        self.assertEqual(len(entity_types), 15)

        schema_md = (REPO_ROOT / "glimmer" / "schema" / "schema.md").read_text(encoding="utf-8")
        m_common_line = re.search(r"^type:\s*<one of:\s*([^>]+)>", schema_md, flags=re.M)
        self.assertIsNotNone(m_common_line, "Missing Common front-matter type:<one of:...> line in schema.md")
        schema_md_enum = {t.strip() for t in m_common_line.group(1).split("|") if t.strip()}
        self.assertEqual(schema_md_enum, set(entity_types), "schema.md Common front-matter type list drifted")

        headings = set(re.findall(r"^### `([a-z0-9-]+)`\s*$", schema_md, flags=re.M))
        for et in entity_types:
            self.assertIn(et, frontmatter, f"Missing top-level entity block `{et}` in frontmatter.yaml")
            self.assertIn(et, headings, f"Missing `### \\`{et}\\`` section in schema.md")

    def test_disambiguated_container_and_code_provenance_fields(self) -> None:
        frontmatter = yaml.safe_load((REPO_ROOT / "glimmer" / "schema" / "frontmatter.yaml").read_text(encoding="utf-8"))
        for node_type in ("method", "run-record"):
            opt = frontmatter[node_type]["optional"]
            for field in (
                "container-image",
                "container-digest",
                "oci-manifest-digest",
                "sif-sha256",
                "workflow-definition-sha",
                "code-commit",
            ):
                self.assertIn(field, opt, f"`{node_type}.optional` missing `{field}`")
            self.assertEqual(
                opt["workflow-definition-sha"],
                "sha256",
                f"`{node_type}.optional.workflow-definition-sha` must be typed `sha256` (file bytes, not git OID)",
            )

    def test_architecture_doc_contracts_and_readme_doc_links_exist(self) -> None:
        arch_path = REPO_ROOT / "docs" / "architecture.md"
        self.assertTrue(arch_path.is_file(), "docs/architecture.md must exist")
        arch_txt = arch_path.read_text(encoding="utf-8")
        for token in (
            runner.RUNNER_VERSION,
            "glimmer-worker-sig-v1",
            "glimmer-run-receipt/1",
            "oci-manifest-digest",
            "sif-sha256",
            "code-commit",
            "RFC 8785",
        ):
            self.assertIn(token, arch_txt, f"docs/architecture.md missing contract token `{token}`")

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("architecture.md", readme)
        # Check every `docs/<file>.md` link or tree entry in README.md resolves on disk
        for rel in set(re.findall(r"docs/[A-Za-z0-9._/-]+\.md", readme)):
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Broken doc reference in README.md: {rel}")
        for tree_doc in re.findall(r"[├└]──\s+([A-Za-z0-9._-]+\.md)\b", readme):
            if tree_doc in ("schema.md",):
                self.assertTrue((REPO_ROOT / "glimmer" / "schema" / tree_doc).is_file())
            else:
                self.assertTrue((REPO_ROOT / "docs" / tree_doc).is_file(), f"Missing docs/{tree_doc} listed in README tree")

        # Verify `_planned` CLI stubs are never falsely advertised as shipped in docs/interop.md
        cli_src = (REPO_ROOT / "glimmer" / "tools" / "cli.py").read_text(encoding="utf-8")
        planned_cmds = set(re.findall(r'_planned\(\s*"([a-z0-9-]+)"', cli_src))
        self.assertIn("export-rocrate", planned_cmds)
        interop_txt = (REPO_ROOT / "docs" / "interop.md").read_text(encoding="utf-8")
        self.assertNotIn("`glimmer export-rocrate` (v0.2) emits", interop_txt)
        self.assertIn("planned CLI stub", interop_txt)
        self.assertIn("prov:Plan", interop_txt)
        self.assertIn("prov:Activity", interop_txt)

    def test_validator_enforces_sha256_code_commit_and_agent_protocol_on_publication(self) -> None:
        import json
        import tempfile
        from glimmer.tools import sync as gsync, validate as gval

        with tempfile.TemporaryDirectory() as td:
            rokb = Path(td)
            (rokb / "method-bad.md").write_text(
                "---\n"
                "id: method-bad\n"
                "type: method\n"
                "name: Bad Method\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "tool: python\n"
                "version: '3.12'\n"
                "oci-manifest-digest: not-a-sha256\n"
                "sif-sha256: sha256:1234\n"
                "code-commit: not-a-40-hex-oid\n"
                "---\n\nBody.\n",
                encoding="utf-8",
            )
            (rokb / "pub-agent.md").write_text(
                "---\n"
                "id: pub-agent\n"
                "type: publication\n"
                "name: Agent Draft\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "pub-status: draft\n"
                "produced-by-agent: claude-opus-5.6\n"
                "---\n\nDraft.\n",
                encoding="utf-8",
            )
            gsync.sync_rokb(rokb)
            schema = gval.load_schema()
            errs, _ = gval.validate(rokb, schema)
            joined = "\n".join(errs)
            self.assertIn("`oci-manifest-digest`", joined)
            self.assertIn("`sif-sha256`", joined)
            self.assertIn("`code-commit`", joined)
            self.assertIn("publication has `produced-by-agent` but no `reasoning-trace`", joined)

            # Verify sync --check accepts compatible glimmer/v0.7.0 index schema without false staleness
            idx_path = rokb / "_glimmer-index.json"
            idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertTrue(gsync._is_compatible_index_schema("glimmer/v0.7.0", idx_doc["schema"]))
            self.assertTrue(gsync._is_compatible_index_schema("glimmer/v0.9.0", idx_doc["schema"]))

    def test_prereg_status_invariance_lint_64hex_firewall_doctor_verdict_and_stamped_pins(self) -> None:
        import tempfile
        from glimmer.tools import doctor, lint, prereg, stamped, sync as gsync

        with tempfile.TemporaryDirectory() as td:
            rokb = Path(td)
            (rokb / "exp-1.md").write_text(
                "---\n"
                "id: exp-1\n"
                "type: experiment\n"
                "name: Exp 1\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "status: planned\n"
                "---\n\nPre-registered plan.\n",
                encoding="utf-8",
            )
            (rokb / "persona-pi.md").write_text(
                "---\n"
                "id: persona-pi\n"
                "type: persona\n"
                "name: PI\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "persona-kind: researcher\n"
                "---\n\nPI.\n",
                encoding="utf-8",
            )
            (rokb / "ds-1.md").write_text(
                "---\n"
                "id: ds-1\n"
                "type: dataset\n"
                "name: Dataset 1\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "---\n",
                encoding="utf-8",
            )
            (rokb / "method-1.md").write_text(
                "---\n"
                "id: method-1\n"
                "type: method\n"
                "name: Method 1\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "tool: python3\n"
                "version: '3.12'\n"
                "---\n\nMethod.\n",
                encoding="utf-8",
            )
            (rokb / "deriv-priv.md").write_text(
                "---\n"
                "id: deriv-priv\n"
                "type: derivative\n"
                "name: Private Deriv\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "provenance-mode: deterministic\n"
                "visibility: local-private\n"
                "canonical-metrics:\n"
                "  acc_pct: 91.2\n"
                "---\n",
                encoding="utf-8",
            )
            (rokb / "finding-1.md").write_text(
                "---\n"
                "id: finding-1\n"
                "type: finding\n"
                "name: Finding 1\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "interpretation: Supported claim\n"
                "status: supported\n"
                "based-on:\n"
                "  - deriv-priv\n"
                "---\n",
                encoding="utf-8",
            )
            (rokb / "rev-1.md").write_text(
                "---\n"
                "id: rev-1\n"
                "type: review\n"
                "name: Blind Review\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "review-mode: blind\n"
                "adjudication: open\n"
                "required-controls:\n"
                "  - motion-control\n"
                "edges:\n"
                "  - type: challenges\n"
                "    target: finding-1\n"
                "---\n",
                encoding="utf-8",
            )
            (rokb / "run-1.md").write_text(
                "---\n"
                "id: run-1\n"
                "type: run-record\n"
                "name: Control Run\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "method: method-1\n"
                "command: python3 run.py\n"
                "provenance-mode: deterministic\n"
                "status: executed\n"
                "container-image: ghcr.io/opsci/pydata:1.0\n"
                "oci-manifest-digest: sha256:" + ("a" * 64) + "\n"
                "code-commit: " + ("b" * 40) + "\n"
                "inputs:\n"
                "  - node: ds-1\n"
                "    sha256: " + ("c" * 64) + "\n"
                "outputs:\n"
                "  - node: deriv-priv\n"
                "    output-path: out/res.json\n"
                "    expected-hash: sha256:" + ("d" * 64) + "\n"
                "replay-verdict:\n"
                "  verdict: mismatch\n"
                "  exit-code: 1\n"
                "edges:\n"
                "  - type: resolves-review\n"
                "    target: rev-1\n"
                "---\n\nRun.\n",
                encoding="utf-8",
            )
            gsync.sync_rokb(rokb)

            # 1. Prereg digest invariant across status: planned -> executed
            b1 = prereg.compute_prereg_bundle(rokb, "exp-1")
            prereg.write_prereg_to_sidecar(rokb, b1, commit_ref="tag-v1")
            exp_txt = (rokb / "exp-1.md").read_text(encoding="utf-8").replace("status: planned", "status: executed")
            (rokb / "exp-1.md").write_text(exp_txt, encoding="utf-8")
            b2 = prereg.compute_prereg_bundle(rokb, "exp-1")
            self.assertEqual(b1["prereg-sha256"], b2["prereg-sha256"])

            # 2. Lint: 64-hex effective-hash, run-record attempts invariance, inputs[].node traversal, claim-bindings firewall
            nodes, _ = lint._load_graph(rokb)
            eff1 = lint.compute_effective_hashes(nodes)
            self.assertEqual(len(eff1["run-1"]), 64)
            self.assertIn("ds-1", lint._upstream_ids(nodes["run-1"]["fm"]))
            nodes["run-1"]["fm"]["attempts"] = [{"attempt-id": "attempt-001", "timestamp": "2026-12-24T01:00:00Z", "verdict": "executed"}]
            eff2 = lint.compute_effective_hashes(nodes)
            self.assertEqual(eff1["run-1"], eff2["run-1"])

            (rokb / "pub-leak.md").write_text(
                "---\n"
                "id: pub-leak\n"
                "type: publication\n"
                "name: Public Draft\n"
                "created: '2026-12-24T00:00:00Z'\n"
                "modified: '2026-12-24T00:00:00Z'\n"
                "pub-status: draft\n"
                "visibility: public\n"
                "claim-bindings:\n"
                "  - label: acc\n"
                "    source: deriv-priv#acc_pct\n"
                "    value: 91.2\n"
                "---\n\nText.\n",
                encoding="utf-8",
            )
            gsync.sync_rokb(rokb)
            lint.stamp_verification(rokb, "pub-leak", "persona-pi")
            nodes_l, _ = lint._load_graph(rokb)
            issues = lint.lint_publication("pub-leak", nodes_l, lint.compute_effective_hashes(nodes_l))
            self.assertIn("FIREWALL_VIOLATION", {i.code for i in issues})

            # 3. Doctor: mismatched replay-verdict on `resolves-review` run-record does NOT clear gating review
            sidecars_doc = {nid: (d["path"], d["fm"], d["body"]) for nid, d in nodes_l.items()}
            rev_audit = doctor._audit_adversarial_reviews(sidecars_doc, strict=True)
            self.assertEqual(len(rev_audit["violations"]), 1)

            # 4. STAMPED: oci-manifest-digest + code-commit earn P.1, P.2, and T.5 credit
            st_rep = stamped.check_stamped(rokb)
            by_code = {it["code"]: it["status"] for it in st_rep["items"]}
            self.assertEqual(by_code["P.2"], "found")
            self.assertEqual(by_code["T.5"], "found")


if __name__ == "__main__":
    unittest.main()
