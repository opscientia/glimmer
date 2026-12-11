# Deep DataLad & `git-annex` Integration

Glimmer and DataLad solve complementary layers of reproducible AI-native science:

- **Glimmer = the agent's *epistemic brain & lab notebook*:** typed research-object graph (`query`, `neighbors`, `search`) that eliminates context bloat (`353.8×` token reduction vs. scanning raw repositories), reduces hallucinations by grounding every claim in pinned artifacts, prevents redundant dead-end experiments, and enforces IRB/PII firewalls and method-amendment gates before bad numbers enter a draft.
- **DataLad = the agent's *cleanroom bench & storage engine*:** `git-annex` custody for multi-GB datasets (`datalad get` / `datalad drop`), clean-tree mutation protection, and immutable `[DATALAD RUNCMD]` replayable execution commits (`datalad run` / `datalad containers-run`).

## Quickstart

```bash
# Install Glimmer with the DataLad + container backend
pip install "glimmer-rokb[datalad]"
# macOS: brew install git-annex  |  Debian/Ubuntu: sudo apt install git-annex

# Verify environment readiness (Tier 1 glimmer-native vs. Tier 2 datalad-backed)
glimmer doctor --env
```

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
