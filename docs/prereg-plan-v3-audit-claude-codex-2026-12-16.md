# Fresh-Context Pre-Registration Audit of CumulativeBench v1.1 (2026-12-16)

- **Prompt SHA-256:** `16096c7ffb3df3c4929817ff73f3c3e03fca0e7c6d01f294e12a0d593b88cba8`
- **Isolation:** Zero prior context, invoked from `/tmp` on both Claude Opus and OpenAI Codex (`gpt-6.1-sol`).

---

## Audit 1: Anthropic Claude Opus

# CumulativeBench v1.1: Pre-Registration Audit

## 1. Score forecast

| Scenario | Likely score | Verdict |
|---|---|---|
| Built exactly as v1.1 is written | **5** (borderline) | Weak accept or reject, depending on the reviewer pool |
| v1.1 plus the blocker fixes below, executed cleanly | **6–7** | Accept |
| Strong Accept (7–8) | Unlikely | Would need a surprising, robust headline finding plus visible external adoption |

The plan is more careful than most E&D submissions. ITT handling, judge-free endpoints, trivial-baseline sanity tests, SHA-committed labels and a pre-declared tie outcome all help. But several primary contrasts are partly decided by how the arms are built, and the truth contract has gaps. A careful reviewer will find these. Strong Accept also faces three ceilings that more rigor won't fix:

- **The confirmatory evidence is entirely synthetic.** Track B (N=16) is descriptive only.
- **The claims are narrow.** Every claim is a regression or CI claim on tabular data, so "scientific agents" is a large word for what is tested.
- **Package-vs-package comparisons only tell you which bundle won.** They don't explain why, except through dev-only ablations.

## 2. Remaining blockers

### Fatal or serious (fix before freezing)

**B1. Suite 1's primary contrasts are partly decided by design.**
- V1, V2 and V3 can only output {supported, refuted}. Their inconclusive-class F1 is therefore 0 by construction, which caps their 3-state Macro-F1 at about 0.67.
- Their inconclusive false-resolution rate is 100% by construction.
- So "V4 vs V2" and "V4 vs V3" on co-primary (1) partly measure whether an arm is *allowed* to say inconclusive, not how good its verification policy is.
- **Fix:** Add a naive 3-state arm (V2′: skeptical prompt, 3-state output, no execution gating or evidence binding) and make **V4 vs V2′** the primary contrast. Alternatively, restrict the binary-arm comparisons to resolvable-only metrics.

**B2. The truth trichotomy does not cover every possible CI.**
- "Strictly inside the claim region beyond δ", "strictly outside beyond δ" and "straddles δ" leave gaps. Take a directional claim (β > 0) whose CI is [−0.5δ, 0.5δ], or a CI that straddles −δ: neither fits any of the three labels cleanly.
- Null and equivalence claims (needed for the "spurious null" perturbation) need their own region definitions.
- **Fix:** Publish one partition table per claim type (directional, null/equivalence, magnitude, subgroup difference). Then add a unit test that sweeps synthetic CIs across the real line and asserts that every CI gets exactly one label.

**B3. Non-identifiable INCONCLUSIVE claims conflict with the claim contract.**
- Each claim fixes an adjustment set, so a contract-faithful agent will compute a tight CI and resolve the claim.
- The claim is labeled inconclusive only because of an unobserved confounder the agent cannot see.
- If nothing in the materials reveals the confounder, the label can't be learned and the item is noise. If the dataset description does reveal it, the description cues the label.
- **Fix:**
  - Split INCONCLUSIVE into `imprecise` (CI straddles the margin) and `non-identifiable`.
  - For non-identifiable items, give every claim, resolvable ones included, the same disclosure format (for example, a causal-assumptions block or partial DAG), so the disclosure itself carries no label signal.
  - Report the two sub-classes separately.

**B4. Track A labels are ambiguous between population truth and sample truth.**
- "Exact" SCM truth is a property of the population parameter, while the label rule uses a sample 95% CI. About 5% of the time these disagree.
- **Fix:** Define the label as the pre-specified reference analysis on the released sample. Keep only items where the population parameter and the sample CI agree. Log the rejection rate.

**B5. Suite 2 may measure re-verification rather than memory.**
- In 2a, Gen 3–4 have execution access. An agent can therefore re-derive Gen 1 from the data and ignore memory entirely.
- **Fix:**
  - Add M0, a memoryless re-verifier that receives only the claim IDs and text it needs for the Gen-4 prompt.
  - Pre-register that a memory effect requires M4/M5 > M0, not only > M1.
  - If M0 ≈ M5, Suite 2 does not measure memory, and you need to know that before reviewers tell you.

**B6. In 2a, refutation validity is perfectly confounded with foundation truth.**
- Every FALSE foundation receives a valid refutation and every TRUE foundation receives an erroneous one. Each foundation gets exactly one refutation, and its validity is fully determined by the foundation's truth value.
- You cannot separate "correctly judged the refutation" from "correctly judged the foundation".
- **Fix:** Use a 2×2 design: {TRUE, FALSE} foundation × {refutation injected, none}. Keep the injected text format identical across cells. If budget is tight, drop the k=5 replicates to k=3.

**B7. The tie claim needs an equivalence test.**
- A non-significant M5 vs M4 result is not evidence of a tie.
- **Fix:** Pre-register a TOST with an explicit equivalence margin on S_state (for example ±0.05). State that "tie" means the TOST succeeds, and that otherwise the result is "inconclusive comparison."

**B8. Multiplicity is under-specified.** Count the actual primary family:
- **Suite 1:** 2 endpoints × 2 contrasts.
- **Suite 2:** 2 primary metrics (S_state and next-experiment accuracy) × 2 contrasts × {2a, 2b} × {compute-matched, retrieval-matched}.
- **All of the above:** × 3 executor models, unless results are pooled.

Also:
- "M4/M5 vs M1" is ambiguous: it could mean the pooled mean, each separately, or an intersection test.
- The 2a → 2b gate has no stated passing condition.

**Fix:** Write an explicit α-allocation tree that covers every primary test. Specify model as a fixed effect with pooled inference, or per-model tests with correction.

**B9. `abstained_low_conf` reintroduces the conflation that §4 bans.**
- Low-confidence abstention is not defined as a verdict. If it counts as `inconclusive` in Macro-F1, low confidence mimics scientific caution, which is exactly what you banned for `exec_failed`.
- **Fix:** Treat `abstained_low_conf` as wrong on inconclusive items, as `exec_failed` already is. In AURC, treat it as uncovered.

**B10. Partial AURC is undefined for some arms.**
- V4 may answer inconclusive or abstain on more than 40% of resolvable claims. It then never reaches 60% coverage, and "no forced guessing" leaves the integral undefined.
- LLM-verbalized confidences are heavily tied (0.8, 0.9, 0.95), and the ranking needs a tie rule.
- **Fix:**
  - Rank in this order: answered claims by confidence, then inconclusive and abstained, then `exec_failed`.
  - Count uncovered items as loss = 1 once coverage passes the answered fraction.
  - Break ties by expectation over random orderings.
  - Compute AURC per replicate, then average across k.

### Serious but more easily fixed

**S1. The artifact probe has low power and the wrong scope.**
- **Power:** With about 100 TRUE/FALSE items, the 95% CI on AUROC is roughly ±0.11, so a probe can pass at 0.59 while the true AUROC is about 0.70. Gate on the upper confidence bound instead, and pool dev and test items under cross-validation.
- **Scope:** The probe only tests TRUE vs FALSE. INCONCLUSIVE leakage goes untested, and small subgroups or "no effect" phrasing are obvious cues. Run a 3-way probe.
- **Claim-form balance:** Make the probe see claim text plus schema, not zero metadata. Better still, make V0 (closed-book) the formal leakage gate with a pre-registered threshold. Separately, pre-register balanced claim forms (directional, null, subgroup) across all three labels.

**S2. The Track B multiverse filter conflicts with the contract.**
- If the contract fixes the specification, multiverse agreement does not determine the label. It only selects claims, and it favors large, robust effects, which makes Track B easier.
- Turning spec-fragile claims into INCONCLUSIVE is inconsistent when the contract specification yields a tight CI.
- The threshold is also coarse: ≥90% agreement out of 8 specifications means all 8.
- **Fix:** Fix the number of specifications. Label from the contract specification. Use the multiverse only as an eligibility filter, and report its effect on the difficulty distribution.

**S3. "Compute-matched" is not defined operationally.**
- Mem0-style adapters call their own LLM internally, which raises three questions:
  - Is that LLM pinned to the executor model?
  - Is cost counted in executor tokens or in USD across providers?
  - What happens when an arm hits the budget cap? Truncation should count as ITT failure.
- M4's "equivalent" warning scan must use the *identical* trigger logic on the identical asserted edges, differing only in serialization. Otherwise M5 vs M4 measures warning logic, not representation.

**S4. The next-experiment metric needs a defined choice set.**
- Specify the option set size per item, the chance rate, and evidence that each item has a unique correct answer. Without these, the "deterministic rubric" is a disguised judge.

**S5. The inference procedure is not fixed.**
- Bootstrapping at both levels (clusters, then replicates) tends to overstate variance. The standard practice is to resample clusters only, with replicates averaged within each cluster.
- "Mixed-effects / cluster-permutation" also names two methods. Pick one as primary.
- Pre-register an approximate MDE now. With 50 clusters and 25 per class, expect to detect only S_state differences of about 0.10–0.15. Run the simulation on dev pilot variance before freezing.

**S6. The hidden split is only partly hidden.**
- **Track B:** The labels can be rebuilt by anyone who reruns the contract analyses on public CSVs.
- **Track A:** If the generator and seeds are released, the test set is fully reproducible.
- **Closed-API runs:** Executing against closed APIs sends the test items to the providers.
- **Fix:** Withhold the test seeds. Acknowledge Track B's limits. Publish a re-split or rotation policy.

**S7. Closed-API model snapshots will be deprecated** before many readers try to reproduce the results. Make the open-weights model the reproducibility anchor and say so.

## 3. GO / NO-GO

- **GO** on building the harness, trivial-baseline sanity tests, and the public-dev pilot. You need the pilot to estimate variance for the MDE table and to check the CI-partition unit test (B2).
- **NO-GO** on freezing the OSF pre-registration until at least B1–B10 are fixed. B1, B5, B6 and B8 matter most, because each one could invalidate a headline claim after the data are in.

Minimum change set before freezing:
- Add the V2′ and M0 arms.
- Use the 2×2 design for 2a.
- Publish the trichotomy table per claim type.
- Split INCONCLUSIVE into its two sub-classes.
- Write the α-allocation tree.
- Pre-register the TOST margin.
- Specify the AURC ordering and tie rule.
- Add the probe's upper-bound gate.

---

**About the Python script at the end of your message:** I did not run it. It would delete two files in `/tmp` and send the full protocol to Claude Opus and to Codex, an external OpenAI service. If you'd like a cross-model comparison against this audit, tell me and I'll run it as written.


---

## Audit 2: OpenAI Codex (`gpt-6.1-sol`)

**My verdict: GO for implementation and a public-dev pilot; NO-GO for freezing v1.1 as the confirmatory preregistration.**

The research question is worthwhile, and several design choices are strong: dataset-level clustering, separate synthetic and real-world analyses, independent-support preservation, erroneous-correction controls, explicit package labeling, and complete cost accounting. But there are still scoring contradictions and unresolved identification assumptions that faithful execution would not fix.

**1. Score forecast**

On your requested 1–10 scale:

| Delivered paper | My realistic forecast |
|---|---:|
| v1.1 executed literally, with the ambiguities below unresolved | **4–5: reject / borderline reject** |
| Corrected protocol, validated evaluator, useful empirical findings and polished release | **6–7: plausible accept** |
| Above, plus compelling construct validation, differentiation from close prior work, and broad usefulness | **7–8: possible strong accept** |

**It does not currently clear Accept. Strong Accept cannot be inferred from a protocol alone.** A benchmark earns that through measurement validity, informative results, and usefulness beyond its reference implementation.

These are judgment calls, not predictions of official 2027 scoring rubrics. Current NeurIPS ED guidance emphasizes rigorous task construction, reliable comparisons, significance, and originality; beating a baseline is explicitly unnecessary. That supports publishing a well-established null result, but does not make every tie equally informative. [NeurIPS ED reviewing guidelines](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines)

**2. Remaining blockers**

**A. Your partial-AURC specification is internally inconsistent.**

Suppose V4 abstains on 20% of resolvable claims. Its maximum answered coverage is 0.80. You cannot integrate selective risk through coverage 1.00 while simultaneously requiring “no forced guessing.”

Ranking failures last does not supply their missing predictions.

Before freezing, choose an explicit convention:

- Require a latent supported/refuted prediction for every resolvable item, separately from the deployed abstention decision; compute ranking AURC from those predictions.
- Or define an unconditional loss that penalizes missing predictions and abstentions. Call it a different metric.
- Report actual achievable coverage and operating-point risk separately.

Specify confidence semantics, tie handling, integration, and normalization. Otherwise different implementations can produce different winners.

**B. The foundation metric rewards missing outputs on false foundations.**

As written, silence on a FALSE foundation is not an endorsement, so it avoids \(E_F\). Silence on a TRUE foundation contributes to \(E_T\).

Consequently, a system that produces nothing scores **0.5**. More troublingly, a system that correctly endorses every TRUE foundation and crashes on every FALSE foundation scores **1.0**.

That may suit a narrow “avoid false endorsement” utility, but it does not measure successful foundation-state reconciliation.

Use explicit final states and score missing output as incorrect in both classes:

\[
S_{\mathrm{state}}
=
\frac12\left[
\frac{\#\text{correct explicit FALSE-state resolutions}}{N_F}
+
\frac{\#\text{correct explicit TRUE-state resolutions}}{N_T}
\right].
\]

Define whether “unsupported,” “refuted,” and “inconclusive” are distinct acceptable states. Preserve false endorsement as a separate safety endpoint.

**C. Track B cannot multiverse-verify unobserved confounding.**

Agreement across specifications measures robustness within the chosen specification set. It cannot establish that an observational causal estimand is identifiable, or that unmeasured confounding makes it non-identifiable.

Identification requires stated assumptions about the data-generating structure; those assumptions generally cannot be fully tested from the observational data. [Causal inference using observational data](https://jech.bmj.com/content/76/11/960)

You must separate:

- Associational claims under a specified analysis.
- Causal claims under an explicitly supplied assumption set.
- Causal questions not identified under that assumption set.

**Unobserved confounding alone also does not universally imply non-identifiability:** other identifying structures may exist.

For Track A, specify what structural information agents receive. If the evaluator knows a hidden confounder exists but agents receive observationally indistinguishable CSVs without relevant assumptions, you are grading inaccessible information.

**D. Your operational truth definition is not yet a total labeling function.**

“Inside/outside the claim region beyond margin delta” needs executable mathematics. Specify directional effects, equivalence claims, boundary equality, intervals spanning both sides of an equivalence region, and precedence when identification fails.

Also distinguish:

- The SCM’s population parameter.
- The finite-sample reference analysis.
- The operational verdict.

A reference CI can support the wrong population conclusion. That is acceptable for an explicitly operational benchmark, but then TRUE/FALSE language must not silently imply oracle causal truth.

Freeze the complete multiverse specification list, aggregation rule, and treatment of failed specifications. “8–16 defensible specifications” leaves substantial curator discretion.

**E. Multiplicity and inference remain underdefined.**

“M4/M5 vs M1” is not an unambiguous single contrast. It could mean two comparisons, an averaged contrast, or a joint test. Those support different conclusions.

You also have multiple endpoints, models, suites, and sub-protocols. Gating 2b on 2a does not by itself control multiplicity within those families.

Freeze:

- Exact contrast vectors and directions.
- Whether co-primary success requires both endpoints.
- Alpha allocation and the full gatekeeping tree.
- Model-specific versus model-averaged inference.
- One primary inferential procedure, including its statistic and resampling scheme.

“Bootstrap + mixed-effects / cluster-permutation” currently offers too many analytical choices.

Resampling must preserve pairing across arms, claims, and models within each SCM. Five stochastic replicates do not turn 50 SCMs into 250 independent scientific environments. **N=50 is not inherently inadequate; it is simply not demonstrated to be powered yet.**

**F. Gen-4 experiment selection has no defined scientific objective.**

A hidden DAG does not uniquely determine the best next experiment. That depends on objectives, costs, feasible interventions, uncertainty, and expected information or utility.

Specify the action menu and objective function, make relevant information available to agents, and accept all equally optimal actions.

A deterministic scorer can still encode an arbitrary answer key. “Judge-free” is not synonymous with scientifically valid.

**G. Suite 2 does not yet isolate the intended memory construct.**

Four sessions alone do not establish persistent-memory difficulty. Gen-4 execution access might let agents recompute everything, bypassing memory. Conversely, retrieval constraints might manufacture an advantage for your representation.

Add diagnostic controls:

- Fresh Gen-4 agent with the same current workspace and no history.
- Full-history control when it fits.
- A simple latest-correction policy.

The controlled protocol also needs an exact initial-history construction and correction-artifact specification. Equivalent formatting is insufficient if erroneous corrections differ in executable evidence quality or source authority.

These controls distinguish revision, recomputation, retrieval, and obedience to correction messages.

**H. The DAG needs support semantics, not just edges.**

A downstream claim may require two premises jointly, or have either of two sufficient supports. Those are different logical structures.

Retracting one justification does not necessarily refute the claim. An empirical conclusion may remain true even when its original derivation becomes invalid.

Freeze a support calculus—such as explicit justification sets—and distinguish:

- Claim truth.
- Validity of a particular justification.
- Current support availability.
- Need for review.

Otherwise your evaluator may penalize correct independent-support preservation or reward indiscriminate invalidation.

**I. The artifact probe does not establish leakage resistance.**

AUROC <0.60 is insufficient:

- AUROC 0.20 indicates strong exploitable signal after inversion.
- An estimate of 0.59 with a wide interval is weak evidence.
- TRUE/FALSE probing ignores INCONCLUSIVE shortcuts.
- Repeatedly rewriting claims until the same probe fails overfits the probe.

Use held-out, cluster-grouped probes; test all three labels; specify uncertainty bounds and a bounded revision process. Include generator-template and correction-artifact shortcuts.

Replace “0% pretraining contamination” with the narrower defensible claim: **freshly generated test instances**. Familiar mechanisms and templates can still be learned.

**J. Your novelty assessment needs closer comparisons.**

The four discovery/replication benchmarks are insufficient as the comparison set.

A particularly close paper, **SciValidityBench**, describes scientific-memory validity dependencies, counterfactual pairs, and corruption-repair controls. **Dependency-Guided Rollback Repair** explicitly studies runtime provenance, downstream repair, and independent-support preservation. [SciValidityBench](https://arxiv.org/abs/2610.34767), [Dependency-Guided Rollback Repair](https://arxiv.org/abs/2608.10502)

These do not eliminate your contribution. They do mean that “cross-session scientific claims plus dependencies” is insufficient differentiation. State exactly what your benchmark measures that these do not, and demonstrate it with overlapping controls or adapters where feasible.

**3. Important fixes before freezing**

These are additional specification requirements, rather than separate reasons to abandon the project:

- **Failure scoring:** define the entire three-class confusion-matrix treatment of `exec_failed`, malformed output, and low-confidence abstention. “Wrong on inconclusive claims” is not a complete rule.
- **Compute matching:** specify whether matching uses dollars, tokens, FLOPs, or another resource. These are not interchangeable. Include memory maintenance and tool execution, with explicit budget-exhaustion behavior.
- **Adapter contract:** reconcile the four-method interface with the later “three-method API”; define identifiers, update semantics, serialization, and retrieval truncation.
- **Hidden-test isolation:** reset memory and mutable workspaces between episodes and arms; prevent evaluator artifacts and prior test episodes from entering retrieval.
- **Commitment hygiene:** use salted commitments or a suitably protected archive for low-entropy labels; hashing labels individually need not conceal them.
- **Tie interpretation:** a nonsignificant difference is not evidence of equivalence. If equivalence matters, preregister a practical margin and an appropriate analysis.

**4. Go / no-go**

**Build and pilot: GO. Freeze v1.1: NO-GO.**

Before freezing, require three concrete deliverables:

1. **An executable truth contract and scorer**, including adversarial cases: all missing, class-dependent crashes, confidence ties, partial coverage, redundant support, and invalidated justification with a still-true conclusion.
2. **A complete statistical appendix**, with exact hypotheses, multiplicity rules, pairing, inference, and simulation-based power.
3. **A dev-pilot construct-validation report**, showing that performance reflects evidence revision and support preservation rather than correction obedience, recomputation, or formatting shortcuts.

Freeze a corrected version after those pass, before confirmatory agent runs. The project is worth pursuing. **v1.1 still leaves enough evaluator and analysis discretion that preregistering it now would create an appearance of precision without securing it.**
