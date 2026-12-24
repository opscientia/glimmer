# Glimmer Architecture, Execution Provenance & Contract Registry

This document traces one analysis execution end-to-end through Glimmer (`v0.9.1`), defines every machine-readable contract and version rule in this repository, explains how DataLad and ReproNim containers map into Research-Object Knowledge Base (RO-KB) nodes, and separates what is **enforced in code today** from what is **recorded** or **planned**.

---

## 1. End-to-End Execution & Provenance Pipeline

```mermaid
flowchart LR
    Code["Code & Recipe\n(script SHA-256 + Git commit\n+ lockfile / container recipe)"] --> RunDef["Run Definition\n(method + inputs[] + command\n+ container coordinates)"]
    Env["Runtime Image\n(OCI @sha256 manifest\nOR DataLad/ReproNim .sif)"] --> RunDef
    Data["Pinned Inputs\n(file SHA-256 / git-annex SHA256E\n+ standards gate)"] --> RunDef
    RunDef --> Exec["Execution Engine\n(glimmer run / rerun,\ndatalad containers-run,\nor glimmer worker)"]
    Exec --> Receipt["Attempt Receipt\n(attempts[] / manifest.json /\nglimmer-run-receipt/1)"]
    Receipt --> Nodes["RO-KB Sidecars\n(run-record + derivative\nwith output-hash)"]
    Nodes --> Check["Index & Audits\n(glimmer sync, validate,\ndoctor --strict, stamped, lint)"]
```

### Stage-by-Stage Lifecycle

1. **Orientation & Pre-Flight (`glimmer summary`, `query`, `lint`):**
   - Agents and researchers inspect `_glimmer-index.json` (`glimmer/tools/query.py`) without loading full Markdown bodies, check `dataset` tabular column profiles (`column-stats`, `degenerate-columns`), and validate `concept` covariate rules (`required-covariates`, `covariate-only-variables`) via `glimmer/tools/lint.py`.
2. **Standards & Pin Gate (`glimmer/tools/run.py`):**
   - Before executing a `run-record`, the runner verifies that every declared input resolves on disk or as a `SHA256E` `git-annex` pointer, matches its recorded content hash, and passes any declared `standard` validator (`validation-gate`). If a container is pinned, host fallback is refused unless `--no-container` is passed explicitly.
3. **Execution (`glimmer run`, `glimmer rerun`, or `glimmer worker`):**
   - **Local CLI / DataLad:** `glimmer/tools/run.py` executes directly, via `datalad run --explicit`, or via `datalad containers-run --explicit` (resolving `.datalad/config` and `<subdataset>/<name>` entries via `glimmer/tools/containers.py`).
   - **Isolated Federated Worker:** `glimmer/tools/worker.py` stages verified inputs on the host, runs inside a network-disabled container (`--network=none`, `--cap-drop=ALL`, `--security-opt=no-new-privileges` for Docker/Podman, or `--containall --net --network=none` for Apptainer/Singularity) pinned to an `@sha256:<64-hex>` digest, scrubs outputs for raw BIDS `sub-*` identifiers, and signs the receipt with an RFC 8032 Ed25519 host key.
4. **Output Verification & Sidecar Writeback:**
   - Outputs are checked at the `run-record`'s tier: `byte-identical` (raw SHA-256), `normalized-content` (canonical JSON/CSV/NIfTI hash), `numeric-tolerance` (`reproduction-tolerance`), or `structural` (verified `reasoning-trace` citations over pinned inputs).
   - Results update `derivative` (`output-hash`, `execution-status`, `exit-code`) and append an immutable entry to `run-record.attempts[]` + `replay-verdict`.
5. **Index Sync & Multi-Invariant Audit (`glimmer sync`, `validate`, `doctor`, `stamped`):**
   - `glimmer sync` recomputes Markdown body `provenance-hash` values and writes `_glimmer-index.json`.
   - `glimmer validate` enforces `glimmer/schema/frontmatter.yaml` + domain profiles (`glimmer/schema/profiles/*.yaml`).
   - `glimmer doctor --strict` enforces epistemic review gates, hash integrity, terminology governance (`glimmer terms`), and PII hygiene.
   - `glimmer stamped` computes a live, stateless evaluation against the STAMPED v0.3.0 reproducibility principles (`docs/stamped.md`).

---

## 2. Canonical Contract Registry

Version axes in `opscientia/glimmer` are explicitly decoupled by compatibility rules and checked in CI by `tests/test_contract_drift.py`:

| Contract / Artifact | Current Identifier | Producer | Verifier / Consumer | Compatibility Rule |
|---|---|---|---|---|
| **Package & Schema Version** | `0.9.1` | `glimmer/schema/glimmer-version`, `pyproject.toml`, `CITATION.cff` | `glimmer/tools/cli.py` (`glimmer version`), `tests/test_contract_drift.py` | Single source of truth for release `major.minor.patch`. |
| **Sidecar Schema Contract** | `schema-version: "0.9.1"` | `glimmer/schema/frontmatter.yaml`, `glimmer/schema/schema.md` | `glimmer/tools/validate.py` | Defines all 15 core entity types, `sha256` / 40-hex `code-commit` formats, allowed edges, and profile merge rules. |
| **Enriched Graph Index** | `"schema": "glimmer/v0.7.0"` .. `"glimmer/v0.9.1"` | `glimmer/tools/sync.py` (`sync_rokb`) | `glimmer/tools/validate.py`, `glimmer/tools/query.py` | `glimmer sync --check` accepts any compatible `glimmer/v0.7*`..`glimmer/v0.9*` index schema when node contents match, so patch releases never break downstream CI. |
| **Runner Provenance Manifest** | `"glimmer-run-version": "glimmer-run 0.9.1"` | `glimmer/tools/run.py` (`RUNNER_VERSION`) | `glimmer/tools/run.py`, external workspace evidence importers | Emitted via `--manifest <path>`; records `summary` and per-run verdicts. |
| **Worker Signed Receipt (v1)** | `"schema": "glimmer-worker-sig-v1"` | `glimmer/tools/worker.py` | `glimmer/tools/worker.py` (`ed25519_verify`), hub verifiers | Ed25519 signature over canonical sorted-key JSON (`operation_id`, `provider_id`, `custody_tier`, `code_sha256`, `input_dataset_hash`, `output_bundle_sha256`, `container_digest`, `network_isolated`, `exit_code`, `waap_evm_address`). |
| **Unified Run Receipt (v1)** | `"schema": "glimmer-run-receipt/1"` | Detached `_receipts/<sha256>.json` (`run.py` + `worker.py`) | Core `validate.py` + hosted workspace verifiers | RFC 8785 (JCS) canonical JSON stored as immutable detached files and referenced via slim `kebab-case` `run-record.attempts[]` pointers (Section 4). |

---

## 3. DataLad, `git-annex` & ReproNim Container Mapping

Glimmer layers typed provenance over DataLad and ReproNim without duplicating large binary files in Git:

1. **Zero-Copy `git-annex` Input Verification (`glimmer/tools/run.py`):**
   - When an input file is an offloaded `git-annex` symlink (`../.git/annex/objects/.../SHA256E-s<bytes>--<hex>.<ext>`), `parse_annex_key()` extracts the content SHA-256 directly from the `SHA256E` key so `glimmer validate` and pre-flight pin checks verify identity without downloading multi-gigabyte archives unless execution requires the bytes.
   - Reruns preserve `git-annex` symlinks instead of overwriting annexed pointers in place.
2. **`datalad run` & `datalad containers-run` (`glimmer/tools/containers.py`):**
   - When `.datalad/config` is present, `glimmer/tools/containers.py` resolves both root-registered containers and subdataset containers (`<subdataset>/<name>`, such as `ReproNim/containers` installed at `code/containers`).
   - `glimmer run` delegates execution to `datalad containers-run --explicit`, recording the resulting `[DATALAD RUNCMD]` commit SHA in `datalad-commit-sha` alongside the local `.sif` image byte hash.
3. **Strict Separation of Container, Recipe & Environment Coordinates:**
   - **Never equate an OCI manifest digest with a `.sif` file hash.** Converting the same `image@sha256:<manifest>` OCI image into Apptainer/Singularity `.sif` twice produces different `.sif` file SHA-256 digests (timestamps/squashfs metadata).
   - Glimmer therefore distinguishes five orthogonal coordinates across `method`, `run-record`, and `glimmer-run-receipt/1`:
     - `code-commit` (40-hex Git commit OID of the code repository) vs. `workflow-definition-sha` (SHA-256 of the entrypoint script's bytes).
     - `oci-manifest-digest` (`sha256:<64-hex>` OCI registry manifest digest used by `docker`/`podman`).
     - `sif-sha256` (`sha256:<64-hex>` raw file digest of a local `.sif` image used by Apptainer/Singularity & `ReproNim/containers`).
     - Environment recipe/lockfile hashes (`Dockerfile` / `Apptainer.def` / `uv.lock` / `conda-lock.yml`) vs. runtime environment-variable map digests (`env_vars_sha256`).

---

## 4. Unified Detached Execution Receipt Specification (`glimmer-run-receipt/1`)

To preserve YAML sidecar readability (`kebab-case`) while guaranteeing byte-identical cryptographic verification across Python, Node.js, and Rust verifiers, Glimmer stores each execution receipt as an **immutable detached RFC 8785 JSON Canonicalization Scheme (JCS) file** at `<rokb>/_receipts/<receipt_sha256>.json` (`snake_case`) and records a slim `kebab-case` pointer in `run-record.attempts[]`:

```yaml
# Inside run-record YAML sidecar (`kebab-case`):
attempts:
  - attempt-id: attempt-001
    timestamp: "2026-12-24T04:00:14Z"
    mode: run
    verdict: executed
    tier: execute
    exit-code: 0
    receipt-sha256: "sha256:<64-hex>"
    receipt-path: "_receipts/<64-hex>.json"
    runner-version: "glimmer-run 0.9.1"
```

Detached `_receipts/<64-hex>.json` payload (`glimmer-run-receipt/1`):

```json
{
  "schema": "glimmer-run-receipt/1",
  "attempt_id": "attempt-001",
  "run_record_id": "run-example",
  "mode": "run",
  "verdict": "executed",
  "definition_sha256": "sha256:<64-hex>",
  "code": {
    "repo": "https://.../code.git",
    "commit": "<40-hex-git-oid>",
    "entrypoint": "analysis/run.py",
    "entrypoint_sha256": "sha256:<64-hex>",
    "dirty": false
  },
  "environment": {
    "kind": "oci-container | datalad-sif | host-unpinned",
    "oci_image_ref": "ghcr.io/opscientia/glimmer-pydata:1.0",
    "oci_manifest_digest": "sha256:<64-hex>",
    "sif_sha256": null,
    "sif_annex_key": null,
    "datalad_container_name": null,
    "datalad_run_commit": null,
    "recipe_sha256": "sha256:<64-hex>",
    "lock_sha256": "sha256:<64-hex>",
    "env_vars_sha256": "sha256:<64-hex>",
    "platform": "linux/amd64"
  },
  "inputs": [
    {
      "node": "dataset-example",
      "sha256": "sha256:<64-hex>",
      "annex_key": "SHA256E-s...",
      "dataset_commit": "<40-hex-git-oid>",
      "verified_where": "local | worker-local"
    }
  ],
  "outputs": [
    {
      "node": "derivative-summary",
      "path": "out/summary.json",
      "raw_sha256": "sha256:<64-hex>",
      "normalized_sha256": "sha256:<64-hex>",
      "normalization": "json-canonical",
      "bytes": 4120
    }
  ],
  "execution": {
    "argv": ["python3", "analysis/run.py"],
    "started_at": "2026-12-24T04:00:00Z",
    "finished_at": "2026-12-24T04:00:14Z",
    "exit_code": 0,
    "timed_out": false,
    "isolation": {
      "requested": "oci-net-none",
      "observed": "oci-net-none"
    }
  },
  "resources": {
    "collector": "con-duct | cgroup-v2 | wallclock | none",
    "wall_ms": 14203,
    "cpu_ms": 11840,
    "peak_rss_bytes": 412876800
  },
  "external": {
    "aex": {
      "operation_id": "sha256:<64-hex>",
      "assignment_nonce": "q-001",
      "worker_id": "swarm-node-a",
      "custody_tier": "open-public"
    }
  },
  "signatures": [
    {
      "key_id": "ed25519:<64-hex-pubkey>",
      "sig": "<128-hex-rfc8032-signature>"
    }
  ]
}
```

**Design invariants of `glimmer-run-receipt/1`:**
- **RFC 8785 (JCS) + domain-separated signatures:** Signatures are computed over `"glimmer-run-receipt/1\n" + JCS(receipt_without_signatures_or_assurance)`, and `receipt_sha256` is `"sha256:" + sha256(JCS(receipt_without_signatures_or_assurance))`. Verifier-assigned `assurance` (`reported | worker-signed | quorum-2of2 | reproduced`) is derived by the verifier/coordinator rather than self-asserted inside the worker-signed body.
- **Integer resource units (`wall_ms`, `cpu_ms`, `peak_rss_bytes`)** avoid IEEE-754 float serialization edge cases across languages; `resources` remains telemetry-only and excluded from output equivalence checks.
- **Explicit env-override hashing:** `env_vars_sha256` hashes only explicit runner/recipe environment overrides (never ambient `os.environ` secrets or tokens).
- **No personal identifiers** (operator emails or home-directory paths) enter the signed payload.
- **Failed or timed-out executions** emit a receipt (`exit_code != 0`) so negative runs and crashes remain auditable.

---

## 5. Truthful Enforcement & Gap Matrix

| Capability / Guarantee | Status | Where Implemented / Tested | Current Limitation |
|---|---|---|---|
| **15-type frontmatter + profile schema validation** | **Enforced** | `glimmer/tools/validate.py`, `tests/test_v07_core.py` | Unknown `domain` names emit a warning and leave domain-specific fields unchecked. |
| **Pre-run input pin & standards gate + no silent host fallback** | **Enforced** | `glimmer/tools/run.py`, `examples/synthetic-provenance/smoke.py` | Native runs (`--no-container`) are permitted when explicitly requested and flagged unpinned. |
| **Single-run project lock & `git-annex` symlink preservation** | **Enforced** | `glimmer/tools/run.py`, `tests/test_run.py`, `tests/test_datalad_integration.py` | Advisory lock scopes to the local filesystem checkout. |
| **Subdataset ReproNim container resolution & `.sif` byte check** | **Enforced** | `glimmer/tools/containers.py`, `tests/test_containers.py` | Does not verify `.sif` rebuild provenance back to an `Apptainer.def` recipe yet (`STAMPED P.3/D.2`). |
| **Epistemic review gate, prose-metric lint & RNG-leak guard** | **Enforced** | `glimmer/tools/doctor.py`, `glimmer/tools/lint.py`, `glimmer/tools/rng_guard.py` | Checks declared `canonical-metrics` and tabular outputs; cannot inspect undeclared external files. |
| **Unified Tier-0 OCI (`--network=none`) & Tier-1 enclave worker (`glimmer worker`)** | **Enforced** | `glimmer/tools/worker.py`, `tests/test_worker.py`, `tests/test_unified_worker.py` | Unifies `--network=none` OCI/Apptainer container execution (`stage_datalad_inputs()`, curated base digests) and `restricted-irb` enclave execution (`macos-seatbelt-strict` / `linux-bwrap`, `O_NOFOLLOW` `hash_directory()`, pinned recipes + owner HMAC/AST guard, `O_CREAT\|O_EXCL` replay journal) with Ed25519-signed `glimmer-run-receipt/1` JCS receipts. |
| **STAMPED v0.3.0 evaluation (`glimmer stamped`)** | **Enforced (report-only)** | `glimmer/tools/stamped.py`, `tests/test_stamped.py` | Stateless audit report; does not mutate sidecars or certify undeclared files. |
| **Body `provenance-hash` in `_glimmer-index.json`** | **Recorded** | `glimmer/tools/sync.py` | Hashes Markdown body text; execution definition hashing (`definition_sha256` over canonical frontmatter fields) lands in `glimmer-run-receipt/1`. |
| **`glimmer-run-receipt/1` detached RFC 8785 JCS receipts** | **Enforced** | `glimmer/tools/receipt.py`, `glimmer/tools/run.py`, `glimmer/tools/worker.py`, `glimmer/tools/validate.py` | Stored at `<rokb>/_receipts/<64-hex>.json` (`snake_case`) and verified by `glimmer validate` via `run-record.attempts[]` pointers. |
| **`con/duct` resource capture inside DataLad & container runs** | **Enforced** | `glimmer/tools/run.py`, `tests/test_receipt_jcs.py` | `--duct` captures wall time and peak RSS into an out-of-tree temp log for both native and DataLad/container runs (`resources` in `glimmer-run-receipt/1`). |
| **Failed-attempt `run-record` + detached receipt persistence** | **Enforced** | `glimmer/tools/run.py`, `tests/test_receipt_jcs.py` | Non-zero exit in `glimmer run --experiment` persists `status: failed`, `derivative.execution-status: failed`, and a detached `_receipts/<64-hex>.json` before raising/exiting non-zero. |
| **CLI `import-bids` and `export-rocrate` bridges** | **Planned CLI stubs** | `glimmer/tools/cli.py`, `docs/interop.md` | Subcommands exit with a planned-feature notice today. |
