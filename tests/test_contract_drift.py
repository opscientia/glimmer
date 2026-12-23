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


if __name__ == "__main__":
    unittest.main()
