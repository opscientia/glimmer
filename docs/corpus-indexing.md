# Cross-Study References & Staged Corpus Indexing

This document specifies how scholarly references (`publication` nodes) connect across multiple Glimmer study workspaces and how Glimmer scales from curated study graphs to the broader open scientific corpus without mirroring raw terabytes.

---

## 1. Are References Nodes in the Glimmer Graph Across Studies?

Yes, at two complementary layers:

1. **Within each study workspace (`graph.json` and `papers.json`):**
   - Every paper, preprint, or cited anchor work is a typed **`publication`** node carrying canonical external identifiers (`doi`, `arxiv`, `pmid`, `openalex_id`), `year`, `venue`, `role` (`study_output` / `project-output` vs. `external-reference` / `platform`), and `audit_verdict` when verified.
   - Inside a study, `publication` nodes link to researchers (`authored-by -> persona`), hypotheses (`addresses-concept -> concept`), claims (`aggregates / supports / contradicts -> finding`), and other papers (`cites -> publication`).

2. **Across studies (canonical DOI identity & explicit cross-workspace federation):**
   - Each workspace keeps an immutable local snapshot (`object_id` content hash) so a single study bundle always verifies offline on its own.
   - When multiple workspaces share a paper (for example, `doi:10.3389/fpsyg.2022.1017317` appearing across both `ads` and `clad` with `project_scopes: ["ads", "clad"]`), the federation and search layer resolves them into **one canonical scholarly work** keyed by normalized identifier (`doi:<lowercase-doi>` or `arxiv:<id>`), preserving the list of every study graph that outputs, replicates, or cites it.
   - Explicit cross-workspace dependencies (`glimmer://<project>/<node-id>`) are resolved and hash-checked by `federate_workspaces.py` into `cross_project_edges` (`references-external`).

---

## 2. Staged Strategy for Full-Corpus Indexing

Rather than mirroring 250M+ raw PDFs or petabytes of primary data upfront, Glimmer expands across the scientific corpus in three deliberate stages:

### Stage 1: Prove the 3-Tier Loop on Curated Subgraphs (Active)
- Validate the end-to-end **Tier-0 -> Tier-1 -> Tier-2** verification and provenance loop on real multi-cohort and cross-discipline benchmarks (`ADS`, `CLAD`, the `163`-dataset `open-neural-commons`, and the `499`-paper Neuroimaging & Theoretical Astrophysics audit).
- Enforce the 7 graph integrity invariants, privacy firewalls for member-gated IRB cohorts, ORCID author-only study stewardship claims, and 2-of-2 container quorum on public replications.

### Stage 2: Zero-Copy Metadata & Pointer Indexers Over OpenAlex + DataCite
Once core graph invariants and Burden-of-Proof gates are proven on curated fields:
- Run streaming **zero-copy indexers** over **OpenAlex** (`250M+` works, authorships, ORCIDs, citation DAGs, retraction flags) and **DataCite** / **Crossref** / **arXiv** dataset-to-paper links.
- Store **compact typed graph records** (canonical IDs, citation edges, deterministic Tier-0 statcheck/retraction verdicts, SHA-256 content hashes, and remote archive pointers such as S3/HTTP/git-annex URLs) rather than copying raw terabytes onto Glimmer hubs.
- Unaudited works enter the graph explicitly marked `unrun` / `tier0-clean` so researchers can search the entire scholarly tree immediately while seeing clearly which subgraphs have passed Tier-2 verification.

### Stage 3: Domain Archive Bridges & Formal Verification Kernels
- Attach zero-copy domain adapters for primary scientific archives:
  - *General & ML:* Zenodo, OSF, Figshare, Dryad, Harvard Dataverse, Hugging Face Datasets.
  - *Life & Brain Sciences:* OpenNeuro, DANDI, Allen Brain Map, NCBI GEO / SRA, UniProt, PDB.
  - *Physical & Quantitative Sciences:* Materials Project, NOMAD, MAST / SDSS / GWOSC, ICPSR.
- Extend Tier-2 proof witnesses beyond empirical container replay and `SymPy`/`Z3` checks to offline **Lean 4**, **Isabelle**, and **Coq** proof kernels for mathematical and theoretical claims.
