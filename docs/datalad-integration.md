# Deep DataLad & `git-annex` Integration

Glimmer and DataLad solve complementary layers of reproducible AI-native science:

- **Glimmer = the agent's *epistemic brain & lab notebook*:** typed research-object graph (`query`, `neighbors`, `search`) that lets an agent look up one claim and its evidence instead of rereading the repository, grounds claims in pinned artifacts, prevents redundant dead-end experiments, and enforces IRB/PII firewalls and method-amendment gates before bad numbers enter a draft.
- **DataLad = the agent's *cleanroom bench & storage engine*:** `git-annex` custody for multi-GB datasets (`datalad get` / `datalad drop`), clean-tree mutation protection, and immutable `[DATALAD RUNCMD]` replayable execution commits (`datalad run` / `datalad containers-run`).

## Quickstart

```bash
# Install Glimmer with the DataLad + container backend
pip install "glimmer-rokb[datalad]"
# macOS: brew install git-annex  |  Debian/Ubuntu: sudo apt install git-annex

# Verify environment readiness (Tier 1 glimmer-native vs. Tier 2 datalad-backed)
glimmer doctor --env
```

Create the dataset with `datalad create -c text2git`. Without it, DataLad locks the graph's Markdown files and Glimmer cannot update them.

## Fail-Closed Enforcement (`glimmer.yaml`)

To ensure neither collaborators nor AI agents silently degrade to host execution when DataLad is expected, add a project-level `glimmer.yaml` at your repository root:

```yaml
require-datalad: true
```

Both `glimmer doctor` and `glimmer run --experiment ...` automatically honor `require-datalad: true` (or `--require-datalad` / `--backend datalad`) and fail closed with installation remediation steps if `datalad`, `git-annex`, or `.datalad/` are missing.

## Unified Execution (`glimmer run --experiment`)

```bash
# Auto-detects .datalad/ and routes through `datalad run --explicit` when available
glimmer run research-program --experiment experiment-c6 -- \
  python3 scripts/run_analysis.py --out analysis/summary.json

# Force DataLad (fail closed if unavailable) or pin a registered DataLad container
glimmer run research-program --experiment experiment-c6 \
  --backend datalad --container-name fmriprep-24 -- \
  python3 scripts/run_analysis.py
```

When executed through the DataLad backend, Glimmer records `provenance-engine: datalad-run` (or `datalad-containers-run`) and the resulting `datalad-run-commit` SHA directly inside the emitted `run-record`.

## Zero-Download `git-annex` Verification (`< 1 ms`)

When inputs or outputs are tracked under DataLad's `SHA256E` annex backend, `parse_annex_key()` reads the verified byte size and 64-hex SHA-256 directly from the symlink target without materializing multi-GB binaries. Both `glimmer run` input pinning and `glimmer doctor` Invariant 6 verify offloaded (`datalad drop`ped) `SHA256E` artifacts in under a millisecond and catch `[INPUT ANNEX SHA DRIFT]` / `[OUTPUT ANNEX SHA DRIFT]` immediately.

## ReproNim containers

[ReproNim/containers](https://github.com/ReproNim/containers) is a DataLad dataset of ready-made neuroimaging containers. Install it as a subdataset and name an image as `<subdataset>/<container>`:

```bash
datalad install -d . -s https://github.com/ReproNim/containers code/containers
datalad get code/containers/images/bids/bids-mriqc--26.1.1.sif

glimmer run research-program --experiment experiment-qc --id run-mriqc \
  --container-name code/containers/bids-mriqc --output out/group.tsv -- <command>
glimmer rerun research-program run-mriqc
```

The run-record stores the container name and the SHA-256 of the image file. `glimmer rerun` refuses to start if the image is missing or its hash has changed. Your superdataset's commit pins the `ReproNim/containers` version.

Not supported yet: running directly from the Singularity Hub or Docker URL, choosing between image versions, and recording the image's git-annex key.

## Containers for other fields

ReproNim's collection is for neuroscience, but Glimmer does not depend on it. Any single-file image (`.sif` or `.simg`) registered with `datalad containers-add` should work the same way. We have not yet run one from another field end to end. Images stored as folders, such as those added from `dhub://`, are refused for now.

| Field | Source of ready-made images |
|---|---|
| Neuroimaging, electrophysiology | [ReproNim/containers](https://github.com/ReproNim/containers), which includes BIDS Apps, Neurodesk and SpikeInterface |
| Genomics, bioinformatics | [BioContainers](https://biocontainers.pro) |
| Statistics in R | [Rocker](https://rocker-project.org) |
| General Python and notebooks | [Jupyter Docker Stacks](https://github.com/jupyter/docker-stacks) |

```bash
# Example: a genomics tool from BioContainers
datalad containers-add samtools \
  --url https://depot.galaxyproject.org/singularity/samtools:1.21--h50ea8bc_0 \
  --call-fmt 'singularity exec {img} {cmd}'
glimmer run research-program --experiment experiment-x --container-name samtools -- samtools --version
```

A lab or field can also share its own collection: a DataLad dataset with images registered in it, installed as a subdataset like ReproNim's.

## Time and memory with con/duct

[con/duct](https://github.com/con/duct) measures a command while it runs. Add `--duct` to a native run:

```bash
pip install con-duct
glimmer run research-program --experiment experiment-qc --backend native --duct -- python3 analysis.py
```

Measurements go under that attempt's `resource-usage`. Hostname, username, environment and paths are not copied. Usage varies between runs, so it never affects whether a result counts as reproduced. Very short commands may finish before duct takes a memory sample. DataLad and container runs are not measured yet.
