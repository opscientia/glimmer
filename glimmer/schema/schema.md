# Glimmer Schema (v0.9.1)

Research-object knowledge-base schema. Sidecars are YAML front-matter (mirrors shimmer-kb's `memory/*.md` pattern) when standalone, or BIDS-native JSON augmented with an `_x-glimmer` block when extending a BIDS sidecar in place. Every node is a file. Edges are properties on the source node.

v0.9.1 hardens epistemic review, pre-execution guards, STAMPED auditing, and container/code provenance coordinates:
- Adds the [`review`](#review) core node type (2-tier open-submission / evidence-gated adversarial review), pre-registration pins (`prereg-commit`, `prereg-sha256`) on [`experiment`](#experiment), tabular profiling (`column-stats`, `degenerate-columns`) on [`dataset`](#dataset), nuisance-shortcut guards (`covariate-only-variables`, `required-covariates`) on [`concept`](#concept), fail-closed `execution-status` / `exit-code` / `tested-variables` on [`derivative`](#derivative), `pid` on all nodes, and `glimmer stamped` evaluation ([`docs/stamped.md`](../../docs/stamped.md)).
- Disambiguates `oci-manifest-digest` (OCI registry manifest `sha256:<64-hex>`) from `sif-sha256` (raw SHA-256 of a local Apptainer/Singularity `.sif` image file), and `workflow-definition-sha` (SHA-256 of script file bytes) from `code-commit` (40-hex Git commit OID) on [`method`](#method) and [`run-record`](#run-record). See [`docs/architecture.md`](../../docs/architecture.md).

v0.9.0 (RFC-009) adds `visibility` (`public | collab-approved | local-private`), `produced-by`, and `attestations` across all node types, plus `canonical-metrics`, `null-or-negative-claims`, and `scope-guards` for prose cohesion linting (`glimmer lint`). v0.8.0 adds zero-YAML `glimmer run <rokb> --experiment <id> -- <cmd>`, append-only `attempts` receipts on [`run-record`](#run-record), and terminology governance (`glimmer terms`).

v0.7.0 closes the everyday authoring, querying, and literature-citation loop:
- Adds the [`reference`](#reference) core node type for external cited literature (distinct from [`publication`](#publication), which represents the project's own written outputs), plus backwards-compatible `role: external-reference | project-output` on `publication` so v0.6 graphs validate cleanly without forced re-typing.
- Adds epistemic stance edges (`supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`, `cites-concept`) across `reference`, `publication`, `concept`, and `finding`, and clarifies `concept-kind` (core structural role) versus local-profile refinements such as `claim-kind`.
- Enriches [`_glimmer-index.json`](#index-file-_glimmer-indexjson) (backwards-compatible superset of `{id, type, path}`) with optional top-level `root-node`, `entrypoints`, `generated-at` and per-node summary metadata + compact `edges` for one-read agent orientation.
- Ships first-class CLI tools (`glimmer summary`, `query`, `neighbors`, `search`, `sync`, `status`, `init`, `hash`, `amend`, `migrate-references`, `install-skill`), a stdlib-only `Bm25Retriever` in `glimmer/tools/retrieval.py`, and a packaged installable Agent Skill (`skills/glimmer/`).

v0.6.0 adds the [`run-record`](#run-record) node type — **one concrete, replayable invocation** (the PROV `Activity`) that binds a method + pinned, standard-validated inputs + expected outputs + the exact command + a pinned container environment + a runner-written verdict, advanced through a `planned → ready → running → executed` lifecycle. It makes the agentic loop (`docs/agentic-loop.md`) *executable*: the runner (`glimmer run` / `glimmer rerun`, `glimmer/tools/run.py`) gates inputs on their standards, replays the command via `datalad containers-run`, and verifies outputs at one of three tiers (byte-identical / numeric-within-tolerance / structural). With it: the core edges `reruns`, `consumes`, `regenerates`, `emits` (plus the optional inverse `regenerated-by` on `derivative`), and `tests-hypothesis` / `addresses-concept` allowed *from* a run-record. v0.6.0 also adds lightweight **method-registry** affordances — a `registry-ref` field and the `implements` / `equivalent-to` / `refines` edges on `method`, so a method points at a cross-project canonical pattern and the runner can *certify* equivalence by output-match — and an optional `validator` hint on `standard` for the runtime gate. (A dedicated `method-pattern` type, a published cross-institution registry, and minimal-path reproduction remain on the federation roadmap.) See [`docs/proactive-provenance.md`](../../docs/proactive-provenance.md).

v0.5.1 adds a core **data-availability** block to `dataset` — `data-remote` (which git-annex special remote / DataLad sibling holds the bytes), `data-provenance`, `data-last-commit`, and `data-liveness` (last reachability check) — so a query over the graph can tell whether a dataset is actually pullable and from where, complementing the DataLad re-fetch coordinates. v0.5 adds the [`instrument`](#instrument) node type (a survey, task, assay, scanner, or device used to *generate* data — the measurement apparatus, distinct from the `dataset` it produces or the `experiment` it delivers), promoted to core because every empirical domain has measurement instruments. With it: two core edges — [`acquired-with`](#acquired-with) (a dataset/experiment → the instrument that produced it) and [`described-by`](#described-by) (a dataset → the experiment/paradigm that describes it). v0.5 also lets a **domain profile declare its own vocabulary** — `node-types:` and `edge-types:` lists — so a domain can add types/edges without touching the core (promote to core once ≥2 domains need it); see [Domain profiles](#domain-profiles). v0.4 adds the [`program`](#program) node type (a study/cohort/initiative as a first-class container) with the universal [`in-program`](#in-program) (same-graph membership) and [`cross-project`](#cross-project) (out-of-graph, namespaced inter-project) edges.

v0.3.1 makes the core schema **domain-neutral**: fields fixed by a domain standard (BIDS modality, fMRI design, Nipype node kind, neuroimaging `output-kind`) move out of the core node types into [domain profiles](#domain-profiles), a curated + local library keyed by `domain`. It also adds the meta-graph social layer: `persona` (a person or role) and `organization` (institution/lab/funder/journal) node types, plus the in-graph attribution edges `authored-by`, `affiliated-with`, `funded-by`, `mentors`, `leads`, and `part-of`. v0.3 adds `experiment` (a task/acquisition paradigm as a first-class node), `concept` (a research question / hypothesis as a first-class node, the unit a research program operates at), and `contributed-by` (a universal attribution edge with out-of-graph contributor targets). v0.2 changes from v0.1: dropped `qc-artifact` and `rater` entity types (over-indexed on QC as the canonical example). Added `finding` between `derivative` and `publication`. Agent identity is now a string field on `finding` and `derivative`, not a separate node type.

## Common front-matter (all node types)

```yaml
---
id: <kebab-case-slug>            # MUST be unique within the dataset
type: <one of: dataset|method|experiment|derivative|finding|concept|standard|publication|reference|persona|organization|program|instrument|run-record|review>
name: <human-readable name>
created: <ISO8601>
modified: <ISO8601>
provenance-hash: <sha256 of the body content; auto-computed>
edges:                           # outgoing edges; each is {type, target, optional metadata}
  - {type: <edge-type>, target: <node-id>, ...}
description: |
  Free-text agent-readable description.
domain: <profile-name>           # optional; selects this node's domain profile
---
```

## Domain profiles

The core schema (`frontmatter.yaml`) defines only **domain-neutral** node types. Any field whose vocabulary is fixed by a domain standard — BIDS modalities, fMRI task designs, Nipype node kinds, neuroimaging output kinds — lives in a **domain profile**, not in the core. A profile is a small YAML file that *augments* one or more core node types with extra `required` / `optional` fields. This keeps the core stable while a library of domains grows around it.

**Where profiles live (two tiers).**
- `glimmer/schema/profiles/<domain>.yaml` — the **curated library**, versioned in this repo. `neuroimaging.yaml` (BIDS) ships today; behavioral (Psych-DS), genomics (GA4GH), etc. are added here over time.
- `<rokb>/_glimmer-profiles/<domain>.yaml` — a **researcher's own** profile, local to one knowledge base. Drop a file here to model a new kind of data without touching the core schema or the shared library. A local profile shadows a curated one of the same name (the validator warns).

Each profile carries its own metadata (`standard`, `standard-url`, `version`, `status: curated|community|local`) so the library is self-describing and maps onto the cross-institution **schema registry** planned in `docs/roadmap.md` (v0.6). See `glimmer/schema/profiles/_profile.schema.yaml` for the format.

**How a node's profile is resolved (most specific wins):**
1. the node's own `domain` field, else
2. the KB-level `default-domain` in `_glimmer-index.json`, else
3. the core schema's `default-domain` (currently `neuroimaging`).

The validator merges the resolved profile's `augments.<node-type>.required` onto the core requirements for that node. A `domain` naming a profile that can't be found is a non-fatal hint (its domain-specific fields go unchecked) — never a hard error, so a KB can reference a standard Glimmer doesn't ship yet.

**Adding a profile** (e.g. `behavioral`):
```yaml
# glimmer/schema/profiles/behavioral.yaml   (curated)  — or
# mykb/_glimmer-profiles/behavioral.yaml    (local)
profile: behavioral
standard: Psych-DS
status: curated
augments:
  dataset:
    required: {participant-id: string}
    optional: {n-trials: int, instrument: string}
  experiment:
    optional: {response-device: string}
```
Then tag a node `domain: behavioral`, or set `default-domain: behavioral` for the whole KB. No validator change is needed — profile merging is generic.

**Profile-declared vocabulary (v0.5).** Beyond augmenting fields, a profile MAY declare domain-specific **node types** and **edge types** the core schema omits:
```yaml
node-types: [cohort-survey]                       # extra node types valid when this domain is active
edge-types: [populates-schema, feeds-instrument]  # extra edges valid (from any node) when this domain is active
```
The validator accepts a node whose `type` is a core type **or** a `node-types` entry from the active profile, and an edge whose type is core/universal **or** an `edge-types` entry from the active profile. Edge *targets* still must resolve in the local index (unless out-of-graph like `contributed-by` / `cross-project`). This lets a domain model its own provenance relations without forking the core — and the rule is "promote a node-type/edge-type to **core** once ≥2 domains need it; keep domain-specific vocabulary in the profile." The shipped `neuroimaging` profile uses this to declare ~21 study-provenance edges (`populates-schema`, `uses-method`, `delivers-task`, `feeds-instrument`, …).

## Entity types + canonical edges

### `dataset`
Research data of any kind. The core `dataset` is **domain-neutral** — it carries only identity, generic provenance (`acquisition-date`, `metrics`), and domain-neutral DataLad re-fetch coordinates. The attributes specific to a *kind* of data (participant, session, modality, …) come from the node's **domain profile** — see [Domain profiles](#domain-profiles). For neuroimaging (standard: BIDS) the profile adds optional `subject-id` / `session` / `modality` / `scanner` / `bids-version` shown below. (Through v0.4 the neuroimaging profile *required* `subject-id`; v0.5 makes it optional so cohort-level, schema, and archive datasets — which have no single participant — validate without a placeholder.)

Canonical edges:
- `produced-by` → `method` node (the acquisition method)
- `derives-from` → upstream `dataset` node
- `acquired-with` → `instrument` node (the apparatus that generated the data) — core, v0.5
- `described-by` → `experiment` node (the paradigm the data was acquired under) — core, v0.5
- `conforms-to` → `standard` node (e.g. BIDS spec version)
- `cited-in` → `publication` node

Example sidecar fields (core fields + the `neuroimaging` profile; `domain` may be omitted when the KB's `default-domain` is neuroimaging):
```yaml
# core (domain-neutral)
datalad-superdataset: "https://github.com/OpenNeuroDatasets/ds000114"
datalad-relative-path: "sub-01/anat/sub-01_ses-test_T1w.nii.gz"
datalad-commit-sha: "abc123..."
datalad-annex-key: "MD5E-s12345--..."
# data availability (v0.5.1) — "can I pull this, and from where?"
data-remote: ["hetzner-storagebox", "box-neuroyouths"]   # the annex special remote(s)/DataLad sibling(s) holding the bytes
data-provenance: "acquired CFMI 3T; DICOM→BIDS; defaced"
data-last-commit: "abc123 (2026-06-15)"
data-liveness: "2026-06-15: reachable"                   # a query over this field tells a user whether the data is pullable
# neuroimaging profile (BIDS)
subject-id: "01"
modality: anat-T1w
scanner: "Siemens 3T TimTrio"
bids-version: "1.11.1"
```

### `acquired-with`
Core provenance edge (v0.5): a `dataset` or `experiment` → the [`instrument`](#instrument) that **generated** the data (scanner, task, questionnaire, assay). Separates *what produced the measurement* (instrument) from *what processed it* (`produced-by` → method) and *the design it was collected under* (`described-by` → experiment). Target resolves in the local index.

### `described-by`
Core edge (v0.5): a `dataset` → the [`experiment`](#experiment) (paradigm) it was acquired under — the inverse direction of `experiment → realized-by → dataset`, available when the dataset is the natural anchor. Target resolves in the local index.

### `experiment`
A task or acquisition **paradigm** — the experimental design under which data is acquired — as a first-class node. Distinct from `standard` because a paradigm is an *active design* (conditions, timing, regressors), not a static spec. E.g. an event-related emotional-film design, a reward task, or resting-state.

Canonical edges:
- `realized-by` → `dataset` node (the data acquired under this paradigm)
- `analyzed-by` → `method` node
- `tests-hypothesis` → `concept` node (the paradigm is designed to test this hypothesis)
- `conforms-to` → `standard` node
- `cited-in` → `publication` node

Core fields are domain-neutral (`task-name`, `conditions`, `duration-sec`, `n-trials`); the fMRI design vocabulary (`design`, `regressors`, `timing-source`, `stimulus-set`) comes from the neuroimaging profile.

Example sidecar fields (core + neuroimaging profile):
```yaml
task-name: emoFilm                 # core
conditions: [REST, NEU, POS, NEG]  # core
design: naturalistic               # neuroimaging profile
regressors: ["salience-SRF ⊗ HRF"] # neuroimaging profile
timing-source: "code/emofilm-timing"
stimulus-set: "stimuli/emofilm/*.avi"
```

### `instrument`
A **measurement apparatus** used to *generate* data: a survey/questionnaire, a behavioral or cognitive task, a biological assay, a scanner, a device, or a piece of acquisition software. Distinct from `dataset` (the data the instrument produces), from `experiment` (the *paradigm* under which an instrument is administered), and from `method` (analysis applied *after* acquisition). Promoted to core in v0.5 because every empirical domain has instruments. A research **battery** is modeled as a parent `instrument` with member instruments pointing at it via `part-of`.

Core fields: `instrument-kind` (one of `scanner`, `task`, `questionnaire`, `assay`, `device`, `software`, `other`), `version`, `upstream-url`. Domain profiles augment with their own fields — the `neuroimaging` profile adds `modality`, `admin` (administration method), `waves`, `timing`, `reference` (instrument citation), `items` (pointer to the actual questionnaire/items + scoring), `doc`.

Canonical edges:
- `part-of` → `instrument` (battery membership) or `program`
- `conforms-to` → `standard` node
- `cited-in` → `publication` node

A dataset or experiment points back at the instrument that produced it with the core [`acquired-with`](#acquired-with) edge. Body is required (describe what the instrument measures and how it is scored).

Example sidecar fields (core + neuroimaging profile):
```yaml
instrument-kind: questionnaire      # core
version: "DUSI-R"                   # core
upstream-url: "https://..."         # core
admin: ACASI                        # neuroimaging profile
waves: "W1-3"                       # neuroimaging profile
reference: "Tarter 1990"            # neuroimaging profile
items: "Box: DUSI/ (scoring.txt)"   # neuroimaging profile
```

### `method`
A named analysis tool, pipeline, or workflow (Nipype Interface, Node, Workflow, FSL binary, Python script).

Canonical edges:
- `applies-to` → `dataset` node
- `produces` → `derivative` node
- `validates-against` → `publication` node
- `requires-standard` → `standard` node
- `composes` → `method` (sub-methods for workflow composition)
- `implements` → the canonical pattern this realizes (typically a `cross-project` registry id)
- `equivalent-to` → `method` (a different implementation that produces the same outputs within tolerance; **runner-certified**, not merely asserted)
- `refines` → `method` (a tuned / modified / fine-tuned variant of)

A method is a reusable f(x), and its **semantic pattern** can outlive one project's graph. The optional `registry-ref` field (a namespaced id like `glimmer-methods:skullstrip-t1w`) names the canonical pattern this method implements; `implements` is its navigable edge. Two methods that produce the same outputs on the same pinned inputs are tolerated as `equivalent-to` (the runner can *certify* this by output-match — see [`docs/proactive-provenance.md`](../../docs/proactive-provenance.md)); a parameter/fine-tuning variant uses `refines`. A dedicated `method-pattern` node type and a published cross-institution registry are deferred to v0.7.

Example sidecar fields (`tool` / `version` / `parameters` are core; `nipype-node-type` comes from the neuroimaging profile):
```yaml
tool: fsl.BET
version: "fsl-6.0.5"
parameters: {frac: 0.5, robust: true}
parameters-hash: "sha256:..."
workflow-definition-sha: "sha256:..."   # SHA-256 of script/workflow file bytes
code-commit: "25727b8..."               # 40-hex Git commit OID of the code repo
oci-manifest-digest: "sha256:..."       # OCI image manifest digest (distinct from .sif file hash `sif-sha256`)
nipype-node-type: Node                  # neuroimaging profile
```

### `derivative`
Output of applying a `method` to a `dataset`. First-class node, not a directory. Carries an output hash so re-runs can be verified.

Canonical edges:
- `produced-by` → `method` node
- `derives-from` → `dataset` or upstream `derivative` node
- `cited-in` → `publication` node
- `supports-finding` → `finding` node

Critical fields:
- `output-hash` — SHA-256 of the output file content; load-bearing for verifiability
- `provenance-mode` — (core, required) `deterministic` (Nipype/FSL deterministic ops), `agent-inferred` (LLM-produced summary), or `stochastic` (e.g., randomized initialization)
- `output-kind` — the kind of output (`volume`, `surface`, `timeseries`, `statistical-map`, …); supplied (and required) by the neuroimaging profile, since the taxonomy is domain-specific

### `finding`
An interpreted assertion grounded in one or more derivatives. The unit between "the pipeline produced this output" (a derivative) and "we wrote a paper about it" (a publication). EVI-aligned: a finding has interpretation text + evidence pointers + verifiable provenance.

Canonical edges:
- `based-on` → `derivative` or `dataset` node (the evidence chain)
- `cited-in` → `publication`
- `challenged-by` → `finding` or `publication` (contradictory evidence)
- `supports` → `finding` or `publication` (reinforcing evidence)
- `addresses-concept` → `concept` node

Required fields:
- `interpretation` — human-readable assertion ("Subject sub-01 T1w brain volume = 1,234,567 mm³")
- `based-on` — list of derivative or dataset node IDs

When `produced-by-agent` is set (an LLM emitted this finding rather than a deterministic computation), the `reasoning-trace` field becomes required. See `docs/agent-protocol.md` for the full verifiability contract.

### `concept`
A research question, hypothesis, or theme as a first-class node — the unit a research **program** operates at (what a grant funds, what a thesis defends, what a meta-analysis examines). Findings and publications point *up* at a concept via `addresses-concept`; the agentic loop decomposes a question *down* into sub-hypotheses via `decomposes-into`. See [`docs/agentic-loop.md`](../../docs/agentic-loop.md).

Canonical edges:
- `decomposes-into` → `concept` (a question decomposed into sub-hypotheses)
- `extends-concept` → `concept` (specialization / theory inheritance)
- `subsumed-by` → `concept` (becomes a special case of a broader concept)
- `competes-with` → `concept` (rival hypothesis)
- `superseded-by` → `concept` (a refined replacement supersedes this one)
- `supports` / `contradicts` → `finding`, `publication`, or `concept`
- `authored-by` → `persona` (who framed / leads this question)
- `funded-by` → `organization` (the funder of this line of work)
- `tested-by-experiment` → `experiment` (a paradigm designed to test this concept)
- `cited-in` → `publication`

Required fields:
- `statement` — the question / hypothesis / theme as a sentence

Optional scientometric fields (scout- / autoresearch-emitted concepts): `outcome-data`, `outcome-access`, `sensitivity`.

Example sidecar fields:
```yaml
statement: "Naturalistic emotional-film fMRI in adolescence predicts violence outcomes in emerging adulthood."
concept-kind: hypothesis
status: under-investigation
falsifiable: true
```

### `standard`
A spec, atlas, template, or protocol. Nodes themselves, not just background metadata, so constraints can be expressed as edges and an agent can read the standard's definition directly.

The optional `validator` field (v0.6) makes a standard **runtime-enforceable**: it tells the runner's pre-run gate how to check conformance — e.g. `validator: {tool: bids-validator, command: "bids-validator {path}", kind: external}` (a zero exit means conformant; `{path}` is the input under test), or `kind: glimmer` to use `glimmer validate` on the graph. A run-record references the standard (input-pin `conforms-to` / `requires-standard`); the runner runs this validator before executing. See [`docs/proactive-provenance.md`](../../docs/proactive-provenance.md).

Canonical edges:
- `defines` → `standard` (sub-standards)
- `versions` → `standard` (relates versions of same standard)

### `publication`
A project's own written output — paper draft, essay, abstract, preprint, or submitted/published manuscript. Aggregates findings and cites project methods, datasets, derivatives, concepts, and external references.

Optional `role` field (`project-output` default, or `external-reference` for backwards compatibility with v0.6 graphs that modeled cited prior work as `publication`). For new graphs in v0.7.0+, prefer [`reference`](#reference) for external cited works.

Canonical edges:
- `cites-dataset` → `dataset`
- `cites-method` → `method`
- `cites-derivative` → `derivative`
- `cites-finding` → `finding`
- `cites-concept` → `concept`
- `cites` → `reference` or `publication`
- `aggregates` → `finding` (this paper aggregates these findings into its argument)
- `addresses-concept` → `concept` (the publication's claim is about this concept)
- Epistemic stance edges: `supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`
- `authored-by` → `persona` (an author of this work, as an in-graph node)

### `reference`
An **external cited work** — a prior paper, book, preprint, technical report, dataset paper, or standard document that the project cites, builds on, or challenges. Distinct from `publication` (the project's own written output): a `reference` never owns local datasets/methods/derivatives and is not expected to emit `cites-*` edges into the local project.

Optional fields: `ref-kind` (`paper|book|preprint|report|chapter|dataset-paper|standard-doc|other`), `pub-status`, `authors`, `year`, `venue`, `doi`, `url`, `citekey`, `title`.

Canonical edges:
- `addresses-concept` → `concept` (this external work bears on this concept)
- Epistemic stance edges: `supports`, `challenges`, `contradicts`, `overlaps-with`, `extends`, `superseded-by`
- `cites` → `reference` or `publication`
- `authored-by` → `persona`

### `persona`
A person (researcher, collaborator) or an organizational role, as a first-class node — the in-graph identity an `authored-by` or `contributed-by` edge can resolve to. Model a `persona` when the social graph matters (who mentors whom, who leads which question); use the lighter `contributed-by` universal edge with an out-of-graph ORCID/email target when you only need attribution, not a node.

Canonical edges:
- `affiliated-with` → `organization` (current or historical affiliation)
- `mentors` → `persona` (advising / supervision relationship)
- `leads` → `concept` / `organization` / `experiment` (drives / heads this)

Required fields:
- `persona-kind` — one of `researcher`, `collaborator`, `role`, `group`

Example sidecar fields:
```yaml
persona-kind: researcher
orcid: "0000-0002-1825-0097"
aliases: ["A. VanMeter", "Ashley S. VanMeter"]
```

### `organization`
An institution, lab, consortium, department, journal, or funding body. Personas affiliate with it, concepts are funded by it, and organizations nest via `part-of`.

Canonical edges:
- `part-of` → `organization` (a lab within a department within a university)

Required fields:
- `org-kind` — one of `institution`, `lab`, `consortium`, `department`, `journal`, `funder`, `other`

### `program`
A research **study, cohort, or initiative** as a first-class node — the *container* that organizes datasets, experiments, concepts, and publications around one research mission. A program may nest inside a parent program via `part-of` (a **subproject** relationship), so multi-study programs form a hierarchy. Distinct from `organization` (the institution that runs it) and `concept` (a question it investigates).

Any node declares membership in a program with the universal [`in-program`](#in-program) edge. Relationships to nodes that live in **another program's graph** use the universal [`cross-project`](#cross-project) edge (out-of-graph, namespaced target) — this is how a subproject inherits a canonical node from its parent, or how a harmonizing analysis connects to both graphs.

Canonical edges:
- `part-of` → `program` (subproject nesting within a parent program, **same graph**)
- `led-by` → `persona` (PI / study director)
- `funded-by` → `organization`
- `includes-dataset` → `dataset`, `includes-experiment` → `experiment`
- `addresses-concept` → `concept`, `cited-in` → `publication`

Required fields:
- `program-kind` — one of `study`, `cohort`, `subproject`, `initiative`, `consortium`

Worked example — the **CLAD** subproject is part of the **ADS** study (separate graphs), and a node it inherits from the parent points back to the ADS-canonical id:

```yaml
# in clad-glimmer:
---
id: program-clad
type: program
program-kind: subproject
name: "Community Life & Adolescent Development (CLAD)"
edges:
  - {type: cross-project, target: "ads-glimmer:program-ads", role: subproject-of-parent}
  - {type: led-by, target: persona-shady-el-damaty}
  - {type: funded-by, target: org-nij}
---
# an inherited node, canonical in the parent ADS graph:
---
id: org-nij
type: organization
org-kind: funder
name: "National Institute of Justice"
edges:
  - {type: in-program, target: program-clad}
  - {type: cross-project, target: "ads-glimmer:org-nij", role: inherited-from-parent}
---
```

### `run-record`
**One concrete, replayable invocation** — the PROV `Activity` that realizes lineage. Where a `method` is a *reusable* tool (one BET, applied to many subjects) and a `derivative` is a *product* (a file + its hash), a `run-record` is *the act*: **this** command, on **these** exact pinned inputs, in **this** pinned container, testing **this** hypothesis, on **this** date. It is the **executable unit of the agentic loop** (see [`docs/agentic-loop.md`](../../docs/agentic-loop.md)) — authored as part of a plan, then run and verified by `glimmer run` / `glimmer rerun` (`glimmer/tools/run.py`). The runner is for **running**, not just reproducing; reproduction is the special case of re-running a record that already executed. Full spec: [`docs/proactive-provenance.md`](../../docs/proactive-provenance.md).

**Lifecycle** (the `status` field): `planned` (authored as part of a concept's decomposition; inputs may be *spec'd* / unpinned) → `ready` (inputs pinned + standard-valid: the runner's gate passed) → `running` → `executed` (outputs hashed, verdict written) / `failed` / `superseded`.

Required fields:
- `method` — node-id of the `method` this run executes (mirror with a `reruns` edge)
- `command` — the exact entrypoint / command line (the `datalad run` `cmd`)
- `provenance-mode` — `deterministic` | `agent-inferred` | `stochastic`; selects the default **verification tier**
- `status` — the lifecycle state above
- `inputs` — list of **input-pins** `{node, datalad-annex-key|datalad-commit-sha, conforms-to?, role}`; the content pin is required unless `status: planned`
- `outputs` — list of **output-pins** `{node (→ a `derivative`), expected-hash, output-path, tier?}`

Key optional fields: `container-image` / `container-digest` (plus explicit `oci-manifest-digest` for OCI registry manifest digests vs. `sif-sha256` for local DataLad/ReproNim `.sif` file bytes — never equate the two), `workflow-script` / `workflow-definition-sha` (file byte SHA-256) / `code-commit` (40-hex Git commit OID), `reproduction-tolerance` (`{default:{rel,abs}, quantities:{<name>:{rel,abs}}}` for the numeric tier), `produced-by-agent` + `reasoning-trace` (required together, for agent/structural runs), `retriever-manifest` (structural tier), and `attempts` (append-only dated execution/replay receipts). The runner writes back two blocks: `validation-gate` (per-input pinned+standard-valid result) and `replay-verdict` (the per-output verdict).

Canonical edges:
- `reruns` → `method` (the method this run executes)
- `consumes` → `dataset` or `derivative` (a pinned input — mirrors `inputs[].node`)
- `regenerates` → `derivative` (an output — mirrors `outputs[].node`; optional inverse `regenerated-by` on the derivative)
- `emits` → `finding` (an interpretation this run produced)
- `tests-hypothesis` / `addresses-concept` → `concept` (loop linkage: ties the run to the question it tests)
- `requires-standard` → `standard` (must bind to input conformance declarations; unbound requirements fail at runtime)

**Output verification tiers** (chosen by `provenance-mode`, overridable per output-pin via `tier`):
- **byte-identical** (`deterministic` default) — compare raw output SHA-256.
- **normalized-content** (explicit output tier) — compare the documented normalized representation; report `normalized-match`, not byte identity.
- **numeric-within-tolerance** (`stochastic` with `reproduction-tolerance`) — re-derive a published number from source and assert `abs(obs−exp) ≤ max(abs, rel·|exp|)`. An empty tolerance means exact equality.
- **structural** (`agent-inferred`) — the honest analogue for LLM/stochastic outputs (see [`docs/agent-protocol.md`](../../docs/agent-protocol.md)): the fresh output JSON must carry a nonempty `reasoning-trace` with supported numeric citations matching pinned input JSON. Prose entailment and scientific validity are not verified. Retriever snapshots are currently unsupported and fail explicitly. See the runner documentation for the executable trace format.

**The standards gate.** A run-record only *references* the standards its inputs must satisfy (via input-pin or input-node `conforms-to`; `requires-standard` must bind to those inputs). Before executing, the runner enforces that each input is **pinned AND valid**, delegating the actual check to the standard's `validator` hint (e.g. `bids-validator`); unavailable or missing declared validators fail. The run-record never reimplements validation; it carries the requirement, and the runner records the outcome in `validation-gate`. A failed gate yields verdict `gate-failed` and **no execution**.

Complete example (deterministic tier, executed):

```yaml
---
id: run-synth-mean-2026-06-22
type: run-record
name: "Run: mean of synthetic signal"
created: '2026-06-22T17:00:00Z'
modified: '2026-06-22T17:00:00Z'
method: method-numpy-mean
command: "python code/compute_mean.py inputs/signal.npy out/mean.json"
provenance-mode: deterministic
status: executed
container-image: "registered-python-environment"
container-digest: "sha256:9f2c..."
inputs:
  - {node: dataset-synth-signal, datalad-annex-key: "MD5E-s4096--3c1e...", conforms-to: standard-synth-signal-v1, role: input-signal}
outputs:
  - {node: derivative-synth-mean, expected-hash: "sha256:1a2b...", output-path: "out/mean.json", tier: byte-identical}
edges:
  - {type: reruns,           target: method-numpy-mean}
  - {type: consumes,         target: dataset-synth-signal}
  - {type: regenerates,      target: derivative-synth-mean}
  - {type: requires-standard, target: standard-synth-signal-v1}
  - {type: tests-hypothesis, target: concept-mean-exceeds-threshold}
---

Binds [[method-numpy-mean]] to pinned, standard-validated input [[dataset-synth-signal]]
and expected output [[derivative-synth-mean]]. `glimmer rerun` must reproduce the output
byte-for-byte. The runner writes `validation-gate` and `replay-verdict` back into this file.
```

### `review`
Two-tier open-submission / evidence-gated adversarial review node. Any human or AI reviewer can attach a `review` challenging, endorsing, or requiring controls on an experiment, finding, concept, derivative, run-record, or publication. When `gating: true` (PI, pre-registered blinded panels, or executable control-bearing reviews), `glimmer doctor --strict` blocks promotion of challenged findings to `status: supported` while `adjudication: open`.

Required fields:
- `review-mode` — `blind` | `informed` | `human-peer` | `community`
- `adjudication` — `open` | `addressed` | `waived`

Optional fields: `reviewers` (list of handles/models), `prompt-sha256` (hash of blind review prompt), `required-controls` (list of falsifiable controls), `gating` (`bool`), `prereg-commit`, `reviewer-signature`, and `impact-outcome` (`pending | confirmed-robustness | modified-claim | falsified-claim | caught-integrity-bug`).

Canonical edges: `challenges`, `requires-control`, `endorses`, `addresses-concept`, `authored-by` → `persona`, and `cites` → `reference` or `publication` (resolved by `run-record` via `resolves-review`).

## Cross-cutting edges (`_universal-edges`)

Some edges are allowed from **any** node type; the validator unions these in regardless of the source node's `edges-allowed`.

### `contributed-by`
Attribution **as an edge**: who (or what) contributed to this node, and in what role. The target is an **out-of-graph contributor identifier** (ORCID URI preferred, else email or a kebab id) — like `publication.authors`, contributors are referenced by stable id, not required to be graph nodes. Role + identity ride as edge metadata. (Once you model contributors as `persona` nodes, the target *may* be a persona node-id; for strict in-graph attribution that the validator checks against the index, prefer `authored-by` → `persona`.)

```yaml
edges:
  - {type: contributed-by, target: "0000-0002-1825-0097", role: pi,       name: "Ashley VanMeter"}
  - {type: contributed-by, target: "researcher@example.org", role: analyzed, name: "Example Researcher"}
```

Suggested roles: `pi`, `scanned`, `qc`, `coded`, `analyzed`, `drafted`, `funded`. The **who-did-what attribution layer** is derived by aggregating `contributed-by` edges across the whole graph (group by target). Because the target is out-of-graph, the validator does not require it to appear in the index.

### `in-program`
Membership: this node belongs to a `program`. The target is a **program node in this graph** (in-graph, validated against the index). Aggregating `in-program` edges yields the membership roster of a study/cohort/subproject.

```yaml
edges:
  - {type: in-program, target: program-clad}
```

### `cross-project`
A relationship to a node in **another project's Glimmer graph**, addressed by a **namespaced id** `<graph>:<node-id>` (e.g. `ads-glimmer:concept-striatum-parcellation`). The target is **out-of-graph** — like `contributed-by`, the validator does **not** require it to appear in the local index — so it carries inter-project claims and parent-canonical references across graph boundaries without a federated index. Use it to (a) declare a subproject's link to its parent program, (b) point an inherited copy at the parent-canonical node, or (c) connect a harmonizing analysis/claim/experiment to the sibling project.

```yaml
edges:
  - {type: cross-project, target: "ads-glimmer:concept-striatum-parcellation", role: harmonizes-with}
  - {type: cross-project, target: "ads-glimmer:org-nij", role: inherited-from-parent}
```

Convention: resolve duplicated nodes to the **parent** project (it owns the canonical node); a subproject keeps an inherited copy that points back with `role: inherited-from-parent`. Cross-graph resolution is by namespace; a future federated index (roadmap v0.7) may validate these targets.

## Index file (`_glimmer-index.json`)

At the dataset root. Lists every node ID + its file path, and in v0.7.0 carries compact orientation metadata emitted by `glimmer sync` so an agent can orient across an entire research graph in a single read without opening every sidecar. Minimal `{id, type, path}` entries remain backwards-compatible.

```json
{
  "schema": "glimmer/v0.9.1",
  "dataset-name": "ds000114-nipype-demo",
  "root-node": "program-demo",
  "entrypoints": ["concept-main-question"],
  "generated-at": "2026-11-26T00:00:00Z",
  "node-count": 4,
  "nodes": [
    {
      "id": "dataset-sub-01-T1w",
      "type": "dataset",
      "path": "datasets/sub-01-T1w.md",
      "name": "sub-01 T1w structural scan",
      "modified": "2026-11-26T00:00:00Z",
      "summary": "Raw T1w anatomical scan for OpenNeuro ds000114 sub-01.",
      "edges": [{"type": "conforms-to", "target": "standard-bids-1.11.1"}]
    }
  ]
}
```

## Wiki-style linking
Within the body of any sidecar, `[[node-id]]` is an inline reference resolvable by the agent.

## Versioning
Each sidecar's `provenance-hash` is computed over the body. The graph state at any time can be hashed into a single dataset-level hash for reproducibility claims.

## Verifiability requirement (agent-produced outputs)

When a `finding` or `derivative` has `produced-by-agent` set (i.e., an LLM or autonomous agent produced it, rather than a deterministic computation), the sidecar MUST include a `reasoning-trace` enumerating:

- `nodes-accessed`: every Glimmer node the agent read during the decision
- `metrics-cited`: which numeric or categorical evidence was load-bearing
- `evidence-summary`: one-paragraph justification citing node IDs inline
- `model-identifier`: the agent's stable identifier
- `timestamp`: when the output was issued

This is a hard schema requirement, not a hint. See `docs/agent-protocol.md`.

## Research-program / scientometric layer (v0.3)

The autoresearch meta-graph layers people, organizations, and hypotheses over
the imaging data layer. Its node types — `concept`, `persona`, `organization` —
are documented in full under [Entity types](#entity-types--canonical-edges)
above; this section records only the v0.3 deltas to the data-layer types:

- `experiment.task-name` is now **optional** — the research-program layer uses
  `experiment` for hypothesis-level study designs with no single task file, and
  adds `depends-on-method` → `method` and `co-acquired-with` → `experiment`/`dataset` edges.
- `publication` may carry `addresses-concept` → `concept` and `authored-by` →
  `persona` edges (scout-emitted literature).

## Project / subproject layer (v0.4)

v0.4 adds the `program` node type (a study / cohort / subproject container) and two
universal edges, making multi-study programs and cross-graph relationships first-class:

- `program` nests via `part-of` → `program` (a **subproject** of a parent study, same graph).
- `in-program` (universal, in-graph) — any node declares membership in a `program`.
- `cross-project` (universal, **out-of-graph**) — a relationship to a node in another
  project's graph by namespaced id (`<graph>:<node-id>`); carries inter-project claims and
  parent-canonical (inherited-copy) references. Added to the validator's out-of-graph
  allowlist alongside `contributed-by`. Backward-compatible; existing sidecars stay valid.
