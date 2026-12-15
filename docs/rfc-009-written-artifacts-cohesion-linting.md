# RFC-009: Written-Artifact Nodes, Freshness & Cohesion Linting, Elected Challenges, References, and Human Verification Co-Dependencies

**Status:** Implemented (Tier-1 deterministic core in `glimmer-rokb v0.9.0`; Tier-2 cached `--semantic` auditor planned for `v0.9.1`)
**Date:** 2026-12-14

---

## 1. Motivation

Glimmer `v0.8.x` guarantees **data → graph** cryptographic and terminological integrity (`glimmer doctor` 8 invariants). However, written scientific artifacts (conference abstracts, manuscripts, grants, technical reports) remained loosely coupled to the live graph: an AI agent or co-author could introduce unmeasured anatomical claims (e.g., `"loops"` when only direct striatocortical pathways were measured), contradict a recorded null finding, drift out of sync when upstream analyses re-ran, or scramble AMA citation ordering without any automated gate.

RFC-009 closes the **graph → prose → human accountability** loop with five primitives:

1. **Written artifacts as first-class nodes (`type: publication`):** Abstracts, papers, grants, preprints, and docs live as typed nodes declaring `artifact-kind`, `snapshot-policy` (`mutable` vs. `frozen`), `upstream-pins`, `references`, `claim-bindings`, and `external-artifacts` (submitted PDFs, receipts, figures).
2. **Transitive freshness (`effective-hash`):** Upstream provenance is checked via transitive Merkle hashing across the DAG (`run-record → derivative → finding → publication`). Mutable drafts fail closed on upstream drift (`STALE_UPSTREAM`); frozen submitted/published snapshots emit non-blocking `NEWER_EVIDENCE_AVAILABLE` notices.
3. **Cohesion linting (`glimmer lint`):** Checks active prose against linked `concept` (`deprecated-aliases`, `scope-guards`), `finding` (`null-or-negative-claims`, `canonical-metrics`), `derivative` (`canonical-metrics` with metric-family typing and rounding tolerance), `reference` (existence, bibliographic completeness, first-appearance AMA / `[@citekey]` order, orphan/dangling checks), and `visibility` firewall boundaries (`public` vs. `collab-approved` vs. `local-private`).
4. **Tolerated, elected challenges (`elected-challenges`):** Scientific disagreement or deliberate framing exceptions are tolerated rather than silenced — but must be explicitly elected into with `target`, `target-hash`, `rule`, `kind`, `rationale`, `elected-by`, and `elected-at`. If the challenged target changes hash, the election expires (`STALE_CHALLENGE_ELECTION`) and requires re-confirmation.
5. **Human verification & computed co-dependency (`attestations` + `glimmer verify` + `glimmer impact`):** Every node separates `produced-by` (agent, script, or human) from human `attestations` (`authored`, `modified`, `verified` pinned to `target-hash` and `scope`). Reverse co-dependency (`consumed-by` and notification blast radius) is computed dynamically from the graph edges so citing an upstream node never mutates its hash.

---

## 2. Schema Extensions (`frontmatter.yaml` v0.9.0)

### `_common` (every node)
- `visibility`: `public | collab-approved | local-private` (default: `public`)
- `produced-by`: string (model/agent ID, script, or persona that authored/edited the node)
- `attestations`: list of `{persona, role: authored|modified|verified, scope?: full|numbers|prose|methods, at, target-hash}`

### `concept`, `derivative`, `finding`
- `concept.scope-guards`: list of `{id, pattern, reason}` (ontology/scope bounds)
- `derivative.canonical-metrics` / `finding.canonical-metrics`: map of `{metric_key: numeric_value}`
- `finding.null-or-negative-claims`: list of `{id, pattern, reason}`

### `publication` (written artifacts)
- `artifact-kind`: `abstract | manuscript | preprint | grant | report | slide-deck | doc`
- `snapshot-policy`: `mutable | frozen` (defaults to `frozen` when `pub-status` in `{submitted, accepted, published}`, else `mutable`)
- `submission-id`: string
- `upstream-pins`: list of `{id, effective-hash? | provenance-hash?}`
- `references`: ordered list of `reference-*` node IDs
- `claim-bindings`: list of `{label, metric, source: "<node-id>#<metric-key>", value}`
- `elected-challenges`: list of `{target, target-hash, rule, kind, rationale, elected-by, elected-at}`
- `external-artifacts`: list of `{kind, path?, url?, sha256?, visibility?, captured-at?}`

---

## 3. CLI Surface

```bash
glimmer lint <rokb> [node-id] [--strict] [--json]
glimmer verify <rokb> <node-id> --by <persona-id> [--scope full]
glimmer impact <rokb> <node-id> [--json]
```

## 4. Roadmap (`v0.9.1+`)

- **Tier-2 Semantic Auditor (`glimmer lint --semantic`):** Hash-cached LLM cohesion check catching paraphrased overclaims and omitted caveats beyond regex `scope-guards`.
- **Automatic Export (`glimmer export --style ama|apa|nature`):** Compiles `[@citekey]` Markdown directly into ordered journal/conference paste formats.
