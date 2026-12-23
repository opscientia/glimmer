# Glimmer Autonomous AI Science Simulator

Project-zone metascience experimental harness built directly on top of the Glimmer v0.7.0 RO-KB schema and CLI (`glimmer/tools/validate.py` and `glimmer/tools/sync.py`).

## What This Tests

Rather than running single-turn agent prompts, this simulator runs a **4-role, multi-round scientific society** (Proposers across 10 disciplinary cohorts, Sandboxed Python Analysts executing real OLS + BH-FDR scripts, Adversarial Replay Auditors, and an Institutional Merge Gate) over a living Glimmer graph.

### Implemented Suites (10 Agents × 3 Rounds Pilot Default)
1. **Suite 1 (`configs/suite1_file_drawer.yaml`):** *File-Drawer & Null-Result Memory Ablation* — compares a **Living Graph** (retaining failed QC pilots and honest nulls) against a **Publication-Bias Control** (retaining only `q < 0.05` survivors).
2. **Suite 2 (`configs/suite2_provenance_vs_pdf.yaml`):** *Provenance-Gated Glimmer Graph vs. Flat-PDF Baseline* — compares typed graph navigation + deterministic SHA-256 replay verification against a static manuscript + raw directory baseline under identical agent rosters.

## Quick Start

### 1. Zero-Cost Deterministic Run ($0.00, full real OLS execution + `glimmer validate`)
```bash
cd examples/metascience-simulator
python3 cli.py run --config configs/suite1_file_drawer.yaml --mode mock
python3 cli.py run --config configs/suite2_provenance_vs_pdf.yaml --mode mock
```

### 2. Live GCP Vertex AI Pilot (Hard $300 Global Spend Cap)
Requires active `gcloud auth login` (or `VERTEX_ACCESS_TOKEN`) and a GCP project with Vertex AI enabled:
```bash
python3 cli.py run \
  --config configs/suite1_file_drawer.yaml \
  --mode vertex \
  --model gemini-2.5-flash \
  --gcp-project YOUR_GCP_PROJECT \
  --gcp-location us-central1 \
  --agents 10 \
  --rounds 3 \
  --run-cap-usd 25
```

All live spend is tracked persistently in `runs/budget_ledger.json` with a hard global cap of **$300.00 USD** (`HARD_GLOBAL_SPEND_CAP_USD = 300.0`). A 10-agent × 3-round pilot on `gemini-2.5-flash` typically costs under $0.50 total across both arms.

### 3. Run Unit & End-to-End Tests
```bash
python3 -m unittest discover -s examples/metascience-simulator/tests -v
```
