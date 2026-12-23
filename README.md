# Glimmer

> **Verifiable Research-Object Knowledge Bases (RO-KB) for AI-native scientific workflows.**
>
> Existing standards (BIDS, DataLad, NIDM, Nipype) give scientific repositories file structure. Glimmer adds the **typed provenance graph**: datasets, methods, run-records, derivatives, findings, concepts, standards, and publications live as plain Markdown sidecars with SHA-256 content pins that humans and AI agents can query, verify, and execute.

[![CI](https://github.com/opscientia/glimmer/actions/workflows/verifier.yml/badge.svg)](https://github.com/opscientia/glimmer/actions/workflows/verifier.yml)
[![PyPI](https://img.shields.io/pypi/v/glimmer-rokb?color=2b67d6&label=pypi%20%7C%20glimmer-rokb)](https://pypi.org/project/glimmer-rokb/)
[![Python](https://img.shields.io/pypi/pyversions/glimmer-rokb)](https://pypi.org/project/glimmer-rokb/)
[![Platform](https://img.shields.io/website?url=https%3A%2F%2Fglimmer.science%2Fresearch%2Fauth%2Fproviders&up_message=online&down_message=offline&label=glimmer.science)](https://glimmer.science)
[![Docs](https://img.shields.io/website?url=https%3A%2F%2Fdocs.glimmer.science&up_message=online&down_message=offline&label=docs.glimmer.science)](https://docs.glimmer.science)
[![License: MIT](https://img.shields.io/github/license/opscientia/glimmer)](LICENSE)
[![Template](https://img.shields.io/badge/github-use%20template-6f42c1)](https://github.com/opscientia/glimmer/generate)

**Links:** [Live Study Platform (`glimmer.science`)](https://glimmer.science) · [Documentation (`docs.glimmer.science`)](https://docs.glimmer.science) · [PyPI (`glimmer-rokb`)](https://pypi.org/project/glimmer-rokb/) · [Changelog](CHANGELOG.md)

---

## Quick start (30 seconds)

### 1. Install the CLI & cross-agent `$glimmer` skill from PyPI

```bash
pip install glimmer-rokb

# Initialize a new Research-Object Knowledge Base (with optional CI + pre-commit gate) and install the agent skill
glimmer init research-program --ci
glimmer install-skill --project .

# Author an experiment, run a zero-YAML analysis, sync, and run the 9-invariant doctor
glimmer add research-program --type experiment --name "Threshold adaptation benchmark"
glimmer run research-program --experiment exp-threshold-adaptation-benchmark -- python analysis/run_model.py
glimmer sync research-program
glimmer doctor research-program --strict
```

`glimmer install-skill` installs the `$glimmer` skill (`.agents/skills/glimmer/`) for Claude Code, Codex, Cursor, and OpenAI/Anthropic agent harnesses. Optional neuroimaging normalization extras install via `pip install 'glimmer-rokb[imaging]'`.

### 2. Explore a live study or connect Claude / ChatGPT / Cursor via MCP

Published Glimmer studies expose both a browser **Study Workspace** and a **Streamable-HTTP MCP server**:

- **Explore studies:** [glimmer.science/explore/](https://glimmer.science/explore/)
- **Connect your AI over MCP:** Sign in at `https://glimmer.science/explore/<study>/`, open **Run with AI**, and click **Generate & Copy MCP Config** to query verified findings, inspect mounted foundation-model workspaces, and run sandboxed Python/PyTorch analyses from your AI client. See [docs.glimmer.science/mcp](https://docs.glimmer.science/mcp).

### 3. Run the portable provenance smoke test from source

```bash
git clone https://github.com/opscientia/glimmer.git
cd glimmer
python -m venv .venv && . .venv/bin/activate
pip install '.[imaging]'
python examples/synthetic-provenance/smoke.py
python -m unittest discover -s tests -v
```

---

## Contributing

Questions, bug reports, related tools and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Key capabilities

- **Live query & BM25 retrieval CLI (`glimmer summary`, `query`, `neighbors`, `search`)**: Metadata-only by default (`--no-body`) so high-degree hubs never overflow LLM context windows, paired with a zero-dependency Okapi `Bm25Retriever` (`glimmer/tools/retrieval.py`). Works over live Markdown RO-KBs and compiled `graph.json` workspace editions (`--graph`).
- **Self-navigable `_glimmer-index.json`**: Backwards-compatible superset of `{id, type, path}` adding `name`, `status`, `subtype`, `claim-kind`, `role`, `modified`, `provenance-hash`, 1-line `summary`, compact `edges`, and `root-node` / `entrypoints`.
- **Clean separation of external literature vs. study outputs**: Typed `reference` nodes for cited prior work alongside `role: external-reference | project-output` on `publication` and epistemic stance edges (`supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`, `cites-concept`).
- **Executable provenance & zero-YAML capture (`glimmer run` / `glimmer rerun` / `glimmer doctor`)**: Run `glimmer run <rokb> --experiment <id> -- <command>` to hash scripts, inputs (`sha256`, git-annex, or git commit pins), and outputs automatically into canonical `run-record` and `derivative` nodes with dated `attempts` receipts, then enforce all 9 epistemic and cryptographic invariants via `glimmer doctor --strict`. Start with [`docs/proactive-provenance.md`](docs/proactive-provenance.md) and [`examples/synthetic-provenance/`](examples/synthetic-provenance/).
- **Containerized DataLad & git-annex qualification**: [`examples/container-provenance/`](examples/container-provenance/) exercises the CLI with real DataLad, git-annex, and Docker in a disposable Linux environment.

---

## Using this repository as a template

1. Click **Use this template** on GitHub (or install `glimmer-rokb` directly into your existing repo).
2. Keep `glimmer/` unchanged if forking; core schema and validator updates land upstream via PRs here.
3. Author your study's typed sidecars in your own project directory (see [`examples/ds000114-nipype/`](examples/ds000114-nipype/) and [`examples/synthetic-provenance/`](examples/synthetic-provenance/)).

## Repository layout

```text
glimmer/
├── schema/
│   ├── schema.md            # RO-KB specification (15 entity types, edge taxonomy, enriched index)
│   ├── frontmatter.yaml     # Machine-readable validator contract
│   └── glimmer-version      # Schema major.minor version
└── tools/
    ├── cli.py               # Unified `glimmer` CLI entrypoint
    ├── validate.py          # Schema validator (core + domain profiles + agent protocol)
    ├── doctor.py            # `glimmer doctor` (9-invariant epistemic + SHA-256 + PII audit)
    ├── query.py             # `glimmer summary` / `query` / `neighbors` / `search`
    ├── retrieval.py         # LiteratureRetriever Protocol + stdlib Bm25Retriever
    ├── sync.py              # `glimmer init` / `add` / `sync` / `status` / `hash` / `amend`
    ├── run.py               # `glimmer run` / `glimmer rerun` (zero-YAML capture + replay tiers)
    ├── skill_installer.py   # `glimmer install-skill`
    └── figure_schema.py     # Schema diagram renderer

skills/
└── glimmer/                 # Installable cross-agent skill (SKILL.md, references/, agents/, scripts/)

examples/
├── synthetic-provenance/    # Portable proactive-provenance fixture & smoke test
├── container-provenance/    # Disposable Linux + DataLad + git-annex + Docker qualification
└── ds000114-nipype/         # Neuroimaging worked example (DataLad + Nipype BET/FAST)

docs/
├── architecture.md          # End-to-end execution pipeline, contract registry & enforcement map
├── agent-protocol.md        # Verifiability contract for agent-produced outputs
├── agentic-loop.md          # Plans-as-issues and structured research loops over RO-KB
├── proactive-provenance.md  # Pre-flight gates, replay tiers, and equivalence receipts
├── datalad-pattern.md       # DataLad + git-annex as the versioned I/O substrate
├── retrieval-adapter.md     # Plugging custom literature retrievers into Glimmer
├── extending-the-schema.md  # Proposing new entity or edge types
├── interop.md               # Mapping to BIDS, NIDM, RO-Crate, JSON-LD, and schema.org
├── stamped.md               # Mapping to the STAMPED reproducibility principles, with gaps
├── design-rationale.md      # Why file-backed typed sidecars over a central database
├── data-hosting.md          # Multi-tier storage and IRB/DUA boundaries
├── paper-citation.md        # Citation metadata and BibTeX
├── roadmap.md               # Upcoming schema & platform milestones
└── faq.md
```

## Core principles

1. **Distributed over files, not locked in a database.** Glimmer graphs survive `git clone`, `datalad export`, and `rsync` with zero bespoke server dependencies.
2. **Typed entities over flat notes.** Distinct node types (`finding`, `run-record`, `method`, `dataset`, `concept`, `reference`) enforce distinct validation rules.
3. **First-class edges.** Every computational and epistemic relationship (`derived-from`, `supports`, `challenges`, `verifies`) is explicit and queryable.
4. **Standards as addressable nodes.** BIDS versions, FreeSurfer releases, and parcellation atlases are pinned nodes in the graph rather than implicit assumptions.
5. **Intrinsic provenance.** Every output carries a content hash and lineage back to its `run-record` and inputs.

## Versioning policy

Glimmer follows semantic versioning at the **schema** level (`glimmer/schema/glimmer-version`). Tooling and CLI improvements that preserve schema compatibility increment patch releases on PyPI (`glimmer-rokb`); schema additions or breaking frontmatter changes increment minor/major versions.

## Citation

If you use Glimmer in your research, please cite:

> El Damaty, S. (2026). *Reproducibility as Knowledge Graph Navigation: Glimmer, a Research-Object Knowledge Base for AI-Native Neuroimaging Analysis.* Preprint / manuscript, 2026.

See [`docs/paper-citation.md`](docs/paper-citation.md) for the BibTeX entry.

## License

MIT. See [`LICENSE`](LICENSE).
