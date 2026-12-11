# Changelog

All notable changes to Glimmer (`glimmer-rokb`) are documented in this file.

## [0.8.1] - 2026-12-11

### Added
- **Zotero / CSL-JSON / BibTeX importer (`glimmer import-zotero <rokb> [source]`)**:
  - Imports Zotero CSL-JSON exports (`.json`), BibTeX exports (`.bib`), Zotero REST API v3 item arrays, or live `--user` / `--group` collections directly into schema-valid `type: reference` nodes.
  - Deduplicates automatically against existing `reference` and `publication` nodes by normalized DOI and title, links optional `--concept` targets with epistemic stance edges (`addresses-concept`, `supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`), supports `--dry-run` and `--json`, and runs `glimmer sync`.

## [0.8.0] - 2026-12-10

### Added
- **Zero-YAML execution wrapper (`glimmer run [rokb] --experiment <id> -- <command...>`)**:
  - Executes the command, computes SHA-256 hashes of the workflow script, inputs, and produced outputs, creates/updates canonical `derivative` and `run-record` nodes in place, advances canonical `experiment` status, and runs `glimmer sync`.
- **Append-only dated execution/replay receipts (`attempts:` on `run-record`, RFC #15)**:
  - Preserves immutable run definitions alongside dated execution and verification attempt records across `glimmer run` and `glimmer rerun --write-verdict`.
- **First-class `sha256` input pins (`#23`)**:
  - `run-record` inputs now accept and cryptographically verify `sha256` pins (alongside `datalad-annex-key` and `datalad-commit-sha`) for local or controlled-access files outside git-annex.
- **Automatic relational edge compilation in `glimmer sync` (`#26`)**:
  - Eliminates the dual-syntax orphan trap by compiling top-level relational fields (`based-on`, `method`, `inputs`, `outputs`, `experiment`, `produced-by`, `derives-from`, `superseded-by`) into `edges:` and `_glimmer-index.json`.
- **Query-before-mint deduplication & strict lifecycle discipline (`glimmer add`, `#26`)**:
  - Warns and blocks duplicate `experiment` / `concept` creation unless `--force` is passed; forbids `status: superseded` on `experiment` nodes and requires `--superseded-by` when superseding `derivative` nodes.
- **Built-in 7-invariant audit & 1-command CI setup (`glimmer doctor [--strict]` & `glimmer init --ci`, `#26`)**:
  - Verifies schema/index sync, 0 broken edges, 0 orphans, grounded findings, lifecycle discipline, live SHA-256 pins + `analysis/**/*.json` coverage, and raw `sub-<ID>` PII leak guards, plus scaffolds `.github/workflows/glimmer-verify.yml` and `.githooks/pre-commit`.

### Fixed
- **Automation-safe exit codes (`#24`)**:
  - `glimmer sync`, `glimmer validate`, and `glimmer status` now exit `0` when `errors == 0` (reserving exit `2` for `--strict` warnings/drift so `set -euo pipefail` scripts never abort on advisory hints).

## [0.7.1] - 2026-11-28

### Added
- **PyPI Trusted Publishing & archival citation metadata**:
  - Added `.github/workflows/publish.yml` to test, build (`python -m build`), validate (`twine check --strict`), wheel smoke-test, and publish `glimmer-rokb` via PyPI OIDC Trusted Publishing on GitHub Release (plus manual TestPyPI/PyPI dispatch).
  - Enriched `pyproject.toml` with authors, classifiers, keywords, and project URLs for PyPI.
  - Added `CITATION.cff` for archival software citation and Zenodo DOI integration.

### Fixed
- **Canonical locked git-annex replay (PR #20)**: Recorded exact BET/FAST outputs in locked annex checkouts and reported incomplete historical output records fail-closed before publishing graph nodes.

## [0.7.0] - 2026-11-26

### Added
- **Live query & traversal CLI (`glimmer/tools/query.py`)**:
  - `glimmer summary <rokb>`: type/status/role breakdowns, star-hub detection, root/entrypoints, modified range, and index enrichment status.
  - `glimmer query <rokb>`: filter by `--type`, repeatable `--field` (`key=value`, `key~=substr`, `key?`), `--rel`, `--direction`, `--source`/`--target`, `--limit`, `--format table|json|paths|ids`, metadata-only by default (`--no-body`) with opt-in `--include-body` / `--body-chars`.
  - `glimmer neighbors <rokb> <id>`: `--hops N` breadth-first traversal with edge filtering and metadata-only default.
  - `glimmer search <rokb> "<query>"`: ranked search with snippet locators and optional `--emit-finding`.
  - `--graph` flag on all query commands to inspect compiled `glimmer-workspace` `graph.json` files.
- **Built-in stdlib BM25 retriever (`glimmer/tools/retrieval.py`)**:
  - Shipped `Bm25Retriever` and `NullRetriever` directly in core (weighted title/summary/body indexing, section/line locators, deterministic index SHA, idempotent on `(id, provenance-hash)`).
- **Rich, backwards-compatible `_glimmer-index.json`**:
  - Optional top-level `root-node`, `entrypoints`, `generated-at` and per-node `name`, `status`, `subtype`, `claim-kind`, `role`, `modified`, `provenance-hash`, `summary`, and compact `edges`.
- **Clean external literature vs. project outputs (Schema v0.7.0)**:
  - Added core `reference` node type (`ref-kind`, `authors`, `year`, `venue`, `doi`, `url`, `citekey`, `pub-status`) for external cited works.
  - Added backwards-compatible `role: project-output | external-reference` on `publication` so v0.6 graphs clear false `publication has no cites-* edges` warnings without forced re-typing.
  - Added epistemic stance edges (`supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`, `cites-concept`) across `reference`, `publication`, `concept`, and `finding`.
- **Authoring, bootstrap & drift detection (`glimmer/tools/sync.py`)**:
  - `glimmer init`, `glimmer sync` (with `--check` and `--build-workspace`), `glimmer status` (body-hash, index, validation, and sibling draft/artifact drift), `glimmer hash`, `glimmer amend`, and `glimmer migrate-references`.
- **Packaged Agent Skill (`skills/glimmer/` + `glimmer install-skill`)**:
  - Cross-agent skill (`SKILL.md`, `agents/openai.yaml`, `references/`, `scripts/glimmer-cli.py`) installable into `.agents/skills/glimmer`, `.claude/skills/glimmer`, or `.codex/skills/glimmer`.

### Changed
- Bumped `glimmer-version`, `frontmatter.yaml`, and `pyproject.toml` to `0.7.0`.
- Added `--strict` and `--json` flags to `glimmer validate`.
- `examples/retrieval-adapter/bm25_retriever.py` now re-exports core `Bm25Retriever` and `NullRetriever`.

## [0.6.0] - 2026-11-11

- Added `run-record` node type and fail-closed `glimmer run` / `glimmer rerun` verifier with standards gates, registered DataLad container execution, four verification tiers, and container qualification evidence.
