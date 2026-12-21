---
id: finding-h1-prior-lit
type: finding
interpretation: Prior literature supports an amygdala-emotional-film → violence-outcome
  link as a testable hypothesis.
based-on:
- publication-jones-2019
- publication-smith-2021
produced-by-agent: anthropic/claude-opus-4
provenance-mode: stochastic
confidence: medium
reasoning-trace:
  nodes-accessed:
  - publication-jones-2019
  - publication-smith-2021
  metrics-cited:
    retrieval-scores:
      publication-smith-2021: 6.5128
      publication-jones-2019: 1.5815
    _note: retriever-native scores; comparable within a retriever_id, not across
  evidence-summary: Retrieved 2 passages over 2 source nodes for query 'amygdala emotional
    film predicts violence outcome'. [[publication-jones-2019]] [[publication-smith-2021]]
  model-identifier: anthropic/claude-opus-4
  timestamp: '2026-06-02T00:00:00Z'
  retriever-manifest:
    retriever: bm25-okapi
    version: '2'
    k1: 1.5
    b: 0.75
    tokenizer: lowercase-alnum
    field-weights:
      title: 3
      summary: 2
      body: 1
    corpus-size: 3
    index-sha: sha256:738d75bff666bba69bf4109e24c4157dfd5cdb220508e8e1b66a652e1f6c8c19
edges:
- type: based-on
  target: publication-jones-2019
- type: based-on
  target: publication-smith-2021
- type: addresses-concept
  target: concept-emofilm-violence-outcome
name: H1 prior-literature finding
created: '2026-06-02T00:00:00Z'
modified: '2026-06-02T00:00:00Z'
provenance-hash: sha256:01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b
---

