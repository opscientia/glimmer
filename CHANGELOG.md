# Changelog

All notable changes to Glimmer (`glimmer-rokb`) are documented in this file.

## [0.9.1] - 2026-12-15

### Added
- **2-Tier Adversarial Review Layer (`type: review`), Public Pre-Registration (`glimmer prereg`), and `glimmer doctor` Invariant #9:**
  - Added first-class `type: review` schema (`review-mode`, `adjudication`, `reviewers`, `prompt-sha256`, `required-controls`, `gating`, `prereg-commit`, `reviewer-signature`, `impact-outcome`) plus `falsified-by` / `stress-tested-by` attribution edges and `resolves-review` on `run-record`.
  - Added `glimmer prereg <rokb> <experiment-id> [--write] [--tag] [--json]` to compute a canonical SHA-256 pre-registration digest over an experiment + linked review `required-controls` + git HEAD and emit copy-pasteable signed `git tag` / OSF timestamp commands.
  - Promoted `glimmer doctor` to **9/9 invariants** with `9-adversarial-review-gate`: open gating reviews (PI, blind panels, or executable `required-controls`) emit `[UNRESOLVED REVIEW CHALLENGE]` (advisory by default, hard failure in `--strict`) until resolved by an executed `run-record` or `adjudication: addressed|waived`, with a `"reviews"` summary block in `--json`.
  - Updated `skills/glimmer/SKILL.md` with the Adversarial Blind Review & Public Pre-Registration protocol and RFC-009 lint workflow.
- **Trial-by-Fire Hardening Guards (`profile_tabular_dataset`, `preflight_hypothesis`, and `glimmer lint` execution/construct gates):**
  - **Schema non-null profiling (`dataset.column-stats`, `dataset.degenerate-columns`):** Zero-dependency tabular profiler flags all-NaN / constant columns (`DEGENERATE_COLUMN_USED`) before autonomous agents waste sessions crashing on them.
  - **Fail-closed execution gate (`derivative.execution-status`, `derivative.exit-code`):** Blocks downstream `finding-*` and `publication-*` prose emission (`EXECUTION_FAILED_UNBLOCKED`) whenever an upstream derivative failed execution, eliminating crash-prose hallucinations structurally.
  - **Domain-general construct / nuisance-shortcut guard (`concept.covariate-only-variables`, `concept.required-covariates`, `derivative.tested-variables`):** Separates QC/nuisance covariates from substantive discovery targets (`CONSTRUCT_QC_SHORTCUT`), preventing autonomous self-improvement loops from reward-hacking on image-quality metrics unless explicitly elected via `elected-challenges`.

- **Containers from subdatasets:** `glimmer run --container-name <subdataset>/<name>` runs images registered in a DataLad subdataset such as ReproNim/containers, and records the image's SHA-256 so `glimmer rerun` can check it (#34).
- **`glimmer run --duct`** records time and memory for native runs with con/duct (#34).
- **Archive imports keep paper and code links** from OpenNeuro and DANDI, with DANDI's stated relation, under `metrics.related_publications` and `metrics.related_code`.
- **Runs that overlap in one project now wait their turn.** Before, DataLad could drop a run's record and Glimmer would store another run's commit. To work in parallel, give each agent its own clone.
- **`glimmer stamped <rokb>`** looks for evidence of the 20 STAMPED principles, suggests next steps, and lists what needs a person to judge. The agent skill explains how to use it (#33).
- **`glimmer doctor` lists results with no run-record**, also under `run-coverage` in `--json`. This is advice and never fails the audit (#39).
- `docs/stamped.md` maps Glimmer to the STAMPED principles, including the gaps (#33).

### Changed
- **The repository now holds the spec, command line and small examples.** Paper drafts, review records and benchmark experiments moved out; earlier versions stay in the Git history.
- **`glimmer worker` refuses jobs that pin a dataset.** It used to sign the job's data hash without checking any data. Jobs with no pinned data still run.

### Fixed
- Archive imports filled in a license when the archive stated none (`CC0` for OpenNeuro, `CC-BY-4.0` for DANDI). They now record it as missing, and store known licenses as SPDX identifiers (#38). **Import such datasets again to remove an invented license.**
- `glimmer run` linked new runs and results to the first study in the graph instead of the experiment's own study. **In graphs with several studies, check the `in-program` links on existing runs.**
- Reusing a run ID kept the script hash and DataLad commit of an earlier attempt.
- `glimmer run` recorded git-annex's internal object path, twice, for any output that git-annex stored, and `glimmer rerun` then refused the record. Outputs and scripts now keep their own paths. **Run-records whose `output-path` starts with `.git/annex/objects` should be made again.**
- `glimmer run` recorded `pinned: true` for DataLad runs with no container. It now means a container image was hashed.
- `glimmer run` stops before executing when the graph's files are locked by git-annex, instead of failing afterwards.
- The OpenNeuro/DANDI importer test was never collected by `unittest`, so CI did not run it.
- `examples/retrieval-adapter` now emits a graph that passes `glimmer doctor --strict`. The graph is committed and audited in CI.

## [0.9.0] - 2026-12-14

### Added
- **Written-artifact freshness & cohesion linting (`glimmer lint`, `glimmer verify`, `glimmer impact`, RFC-009):**
  - First-class written-artifact fields on `publication` (`artifact-kind`, `snapshot-policy: mutable|frozen`, `submission-id`, `upstream-pins`, `references`, `claim-bindings`, `elected-challenges`, `external-artifacts`) plus universal `_common` verification & visibility fields (`visibility`, `produced-by`, `attestations`).
  - Transitive Merkle `effective-hash` freshness checks (`STALE_UPSTREAM` on mutable drafts; non-blocking `NEWER_EVIDENCE_AVAILABLE` on frozen submitted/published snapshots).
  - Metric-family typed canonical number verification (`%`, `dz`, `r`, `rho`, `t`, `Idiff`) with rounding tolerance and explicit `claim-bindings`.
  - Ontology `scope-guards` (`concept`) and `null-or-negative-claims` (`finding`) cohesion checks with tolerated, hash-pinned `elected-challenges` (expiring automatically on `STALE_CHALLENGE_ELECTION`).
  - Reference provenance & citation order linting (`[@citekey]` and AMA superscript first-appearance ordering, orphan/dangling detection, metadata completeness) and monotonic visibility firewall enforcement (`public` vs. `collab-approved` vs. `local-private`).
  - `glimmer verify <rokb> <node-id> --by <persona-id>` stamps live-hash human attestations (invalidated automatically on any subsequent edit) and `glimmer impact <rokb> <node-id>` computes reverse-edge co-dependency blast radius without mutating upstream hashes.
  - Added full specification (`docs/rfc-009-written-artifacts-cohesion-linting.md`) and unit test suite (`tests/test_lint.py`).

## [0.8.3] - 2026-12-13

### Added
- **Literature-grounded terminology governance (`glimmer doctor` Invariant #8 + `glimmer terms <rokb>`):**
  - Added first-class optional terminology governance fields to `type: concept` in `frontmatter.yaml`: `canonical-term`, `units`, `literature-sources`, `coined-term-justification`, and `deprecated-aliases`.
  - Promoted `glimmer doctor` to **8/8 invariants** with `8-terminology-grounding` and a `terminology.hygiene-score` (`0–100`) in JSON output, blocking ungrounded canonical terms (`[UNGROUNDED TERM]`) and flagging any use of `deprecated-aliases` across active findings, derivatives, experiments, and publications (`[DEPRECATED ALIAS]`).
  - Added `glimmer terms <rokb> [--json]` to list canonical literature-grounded terms, units, grounding citations, and deprecated aliases as a mandatory pre-flight before authoring figures, metrics, or findings.
  - Updated the packaged `skills/glimmer/SKILL.md` so every fresh `glimmer install-skill` user and AI agent enforces literature-grounded terminology automatically.

## [0.8.2] - 2026-12-12

### Added
- **Deep DataLad & `git-annex` integration (`glimmer-rokb[datalad]`, `#30`)**:
  - `glimmer doctor --env`, `--require-datalad`, and project-level `glimmer.yaml` (`require-datalad: true`) fail-closed preflight checks across `git`, `git-annex`, `datalad`, `datalad-container`, and OCI/Apptainer runtimes.
  - Unified `--backend {auto,datalad,native}` and `--container-name` routing in `glimmer run --experiment <id>`, invoking `datalad run --explicit` / `datalad containers-run` inside DataLad datasets and recording `datalad-run-commit` + append-only `attempts` receipts.
  - `<1 ms` zero-download `SHA256E` `git-annex` symlink verification (`parse_annex_key`) flagging `[INPUT ANNEX SHA DRIFT]` without downloading multi-GB binaries.
- **Canonical OpenNeuro & DANDI Archive importers (`glimmer import openneuro|dandi|catalog`, `#30`)**:
  - Queries official OpenNeuro GraphQL and DANDI REST APIs directly with zero bytes downloaded, seeding schema-valid BIDS and NWB `dataset` sidecars pinned to upstream DataLad 40-char `hexsha` commits and DOIs.
- **Federated container compute worker CLI (`glimmer worker`, `#31`)**:
  - `glimmer worker init|join|status|run-once|daemon|verify-receipt`: enrolls isolated `--network=none` container compute nodes (Docker, Podman, Apptainer/Singularity) with pure-stdlib RFC 8032 Ed25519 receipt signing (`0o600` keypair), optional WaaP EVM (`0x...`) reward/identity binding, host-staged `datalad get` slicing, and local `sub-*` PII scrubbing.
- **Autonomous discovery benchmark & Paper 03 (`examples/autonomous-discovery-bench/`, `papers/03-autonomous-discovery/`, `#30`)**:
  - Multi-vendor evaluation (`gemini-3-flash-preview`, `claude-sonnet-5-5`, `gpt-6-astra`) covering clean-regime multi-cohort gains (`Exp 1–4`) and adversarial breaking points (`Exp 5`) over the 163-dataset (`61.75 TB`) Open Neural Discovery Commons (`opscientia/open-neural-commons-glimmer`).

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
