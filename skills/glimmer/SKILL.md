---
name: glimmer
description: Orient, query, search, author, sync, and validate a Glimmer Research-Object Knowledge Base (RO-KB) over typed YAML-frontmatter Markdown sidecars. Use when initializing a research graph, exploring claims/literature/methods/experiments/datasets without overflowing context, checking provenance hashes or draft/artifact drift, or maintaining canonical nodes. Hand off workspace HTML bundling, browser views, and public release manifests to $glimmer-workspace.
---

# Glimmer RO-KB Workflow

Use Glimmer to keep a project's canonical scientific graph accurate, queryable, and aligned with active drafts and artifacts. Prefer the installed `glimmer` CLI; if `glimmer` is not on `PATH`, invoke `python3 scripts/glimmer-cli.py <subcommand> ...` (bundled in this skill) which resolves `glimmer`, `python3 -m glimmer.tools.cli`, or a project's `vendor/glimmer/`.

Read the project's `AGENTS.md` (if present) before editing any canonical graph. Never modify vendored `vendor/glimmer/` inside a downstream project, and never rewrite immutable original source files or `sources/**/SHA256SUMS`.

## 1. Orient in One Pass (Never Open Every File)

Start every session by summarizing the graph and inspecting its enriched `_glimmer-index.json` (which carries `name`, `status`, `subtype`, `role`, `modified`, `summary`, and compact `edges`):

```sh
glimmer summary <rokb>
```

Check `node-count`, `by-type`, `star-hubs` (nodes with degree ≥ 10 such as `program-*`), `root-node`, `entrypoints`, and whether the index is enriched. If the graph has not been initialized yet, bootstrap it with:

```sh
glimmer init <rokb> --name "<project>" --with-profile --agents-snippet --ci
```

## 2. Query & Traverse Safely (Metadata-Only by Default)

All read commands omit Markdown bodies by default (`--no-body`) so traversing star hubs never blows up context. Opt in with `--include-body` or `--body-chars 600` only for the specific nodes you need to read in full.

```sh
glimmer query <rokb> --type concept --field status=open
glimmer query <rokb> --type reference --rel challenges
glimmer neighbors <rokb> <node-id> --hops 1 --limit 25
glimmer search <rokb> "adaptive threshold feedback delay" -k 8
```

Pass `--graph exports/workspace/graph.json` to query a compiled workspace edition with the same flags. See [CLI & Query Reference](references/cli-and-query.md) for all filters (`key=value`, `key~=substr`, `key?`, `--direction`, `--format json|paths|ids`, `--emit-finding`).

## 3. Author with Epistemic Discipline

- **External literature vs. project outputs:**
  - Model cited prior work as **`type: reference`** (under `references/`), with bibliographic metadata (`authors`, `year`, `venue`, `doi`/`url`, `citekey`, `ref-kind`) and epistemic stance edges — never local `cites-dataset` / `cites-method` edges.
  - Model the project's own manuscripts, essays, and abstracts as **`type: publication`** (`role: project-output`) with `cites-*` / `aggregates` / `cites-concept` edges.
  - In existing v0.6 graphs that use `type: publication` for external papers, set `role: external-reference` (or run `glimmer migrate-references <rokb> --mode role|type`) instead of fabricating fake `cites-*` edges.
- **Record *how* evidence relates, not just *that* it relates:** Prefer epistemic stance edges (`supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`) alongside `addresses-concept` so downstream readers and agents can distinguish reinforcing precedent from boundary conditions or conflicting evidence.
- **Terminology & literature grounding (Pre-Flight Rule):** Before naming any new metric, construct, figure axis, or finding, run `glimmer terms <rokb>` to inspect the graph's canonical literature-grounded terms, units, and deprecated aliases.
  - Reuse established literature terms whenever they exist; register each canonical term as a `type: concept` node carrying `canonical-term`, `units`, `literature-sources` (authoritative DOIs/citations), and optional `deprecated-aliases`.
  - Never coin an ad-hoc label unless it carries an explicit `coined-term-justification:` explaining why existing literature terminology is insufficient. `glimmer doctor` Invariant #8 blocks ungrounded canonical terms and flags any use of `deprecated-aliases` across active findings, derivatives, experiments, and publications.
- **Keep `concept-kind` and local profile fields orthogonal:** Always keep core `concept-kind` (`research-question|hypothesis|theme|construct`) as the structural discriminator; use domain-profile fields (`claim-kind`, `evidence-status`, `design-status`) as orthogonal epistemic annotations.
- **Preserve honesty boundaries:** Never promote proposed studies, drafts, or cited literature into observed findings. Agent-generated `finding`, `derivative`, or `run-record` nodes must carry a grounded `reasoning-trace`.
- **Adversarial Blind Review & Public Pre-Registration:** Before promoting a high-stakes `finding` to `status: supported` or running a decisive benchmark, pose the question *blindly* (redacting conclusions) to an independent reviewer/model family, log a `type: review` node with `prompt-sha256` and concrete `required-controls`, publicly timestamp the `experiment` with `glimmer prereg <rokb> <exp-id>`, and resolve controls via executed `run-record`s (`resolves-review`). Blind multi-agent review is **adversarial QA, not a vote on scientific truth** — only PI, blinded panels, or executable control-bearing reviews gate promotion under `glimmer doctor --strict` (Invariant #9).
- **Written-Artifact Freshness & Cohesion Linting (`RFC-009`):** Before submitting an abstract, preprint, or manuscript node (`type: publication`), run `glimmer lint <rokb>` (checks transitive Merkle freshness, typed canonical numbers, scope guards, elected challenges, citations, and visibility firewalls) and `glimmer verify <rokb> <node-id> --by <persona-id>` after human review.
- **Keep fast-moving drafts lightweight:** Let working prose iterate freely in `writing/` or scratch notes; register canonical milestones, submitted versions, and reviewed artifacts into the graph and `workspace.json` at milestone boundaries rather than thrashing node hashes on every sentence edit. Record method changes via `glimmer amend <rokb> <method-id> "<reason>"`.

See [Epistemic Authoring Guide](references/epistemic-authoring.md) for node templates and edge conventions.

## 4. Sync, Run, Validate & Catch Drift

Execute reproducible analyses without manual YAML authoring, and audit all 9 epistemic, terminology, adversarial-review, and cryptographic invariants before finishing edits:

```sh
glimmer terms <rokb>
glimmer add <rokb> --type experiment --name "<Experiment Title>"
glimmer prereg <rokb> <exp-id> --write
glimmer import openneuro <rokb> ds004798 --sync
glimmer import dandi <rokb> 000623 --sync
glimmer import-zotero <rokb> library.json --concept <concept-id> --stance supports
glimmer doctor --env --require-datalad
glimmer run <rokb> --experiment <exp-id> --backend auto -- python analysis/run_model.py
glimmer worker join --hub https://glimmer.science --waap 0xYOUR_WAAP_ADDRESS
glimmer lint <rokb>
glimmer verify <rokb> <pub-id> --by persona-pi
glimmer impact <rokb> <node-id>
glimmer sync <rokb>
glimmer doctor <rokb> --strict
```

- `glimmer import openneuro|dandi|catalog` indexes canonical DataLad-native BIDS and NWB archives directly from official OpenNeuro GraphQL and DANDI REST APIs with zero bytes downloaded; `glimmer doctor --env` verifies DataLad/`git-annex`/container readiness (`<1 ms` zero-download `SHA256E` symlink checks).
- `glimmer worker join|daemon|run-once|verify-receipt` enrolls an isolated `--network=none` container compute node (Docker, Podman, or Apptainer) with local `0o600` Ed25519 receipt signing and optional WaaP EVM binding.
- `glimmer import-zotero` ingests Zotero CSL-JSON, Zotero REST API v3 JSON, BibTeX (`.bib`), or live `--user` / `--group` Zotero collections into deduplicated `type: reference` nodes with optional epistemic stance edges.

- `glimmer add` checks for semantically overlapping `concept`/`experiment` nodes before minting duplicates and enforces strict lifecycle transitions (`experiment` updated in place; `derivative` supersession requires `--superseded-by`).
- `glimmer status` surfaces body-hash mismatches, stale `_glimmer-index.json`, schema errors/warnings, and **draft/artifact drift**.
- `glimmer sync` recomputes body `provenance-hash` values, auto-compiles relational fields (`based-on`, `method`, `inputs`, `outputs`, `experiment`, `superseded-by`) into `edges:`, regenerates `_glimmer-index.json`, and exits `0` when `errors == 0` (`--strict` exits `2` on warnings).
- `glimmer doctor --strict` enforces all 9 invariants (schema/index freshness, 0 broken edges, 0 orphans, grounded findings, lifecycle discipline, live SHA-256 script/input/output checks, raw `sub-*` PII firewall, literature-grounded terminology hygiene, and the adversarial review promotion gate).

See [Sync & Drift Guide](references/sync-and-drift.md) for CI checks, migration, and recovery.

### Make a project reproducible by others (STAMPED)

Use this when asked to make a project STAMPED, reproducible, or ready to share.

1. Run `glimmer stamped <rokb>`. It looks for evidence of 20 requirements and suggests next steps.
2. Fix `must` items first. Usually: put the project in DataLad (`datalad create -c text2git --force`), then record each result with `glimmer run --experiment`.
3. For neuroimaging tools, prefer a ready-made ReproNim container: `datalad install -d . -s https://github.com/ReproNim/containers code/containers`, then `glimmer run ... --container-name code/containers/<name>`.
4. Run `glimmer rerun` on each run-record, then `glimmer stamped` again.
5. Save the result on the study with `--program <id> --write`. Record a person's decision with `--judge M.3=met --by <persona> --note "<reason>"`, only when they made it.
6. Ask the user about every item marked `?`. Never choose a license, or decide that data may be shared, for them.

Report what was found and what is missing. Never call a project "STAMPED-compliant": the command finds evidence, and people judge compliance.

## 5. Handoff to `$glimmer-workspace`

Keep separation of concerns clean:
- Use **`$glimmer`** for canonical graph authoring, querying, search, provenance sync, and drift detection.
- Hand off to **`$glimmer-workspace`** when configuring `workspace.json`, building offline/private HTML editions (`build_workspace.py`), validating browser views, or preparing a reviewed exact-byte public release (`--audience public --release release.json`).
