# Fresh-Context Pre-Registration Audit of CumulativeBench v1.0 (2026-12-16)

- **Prompt SHA-256:** `3be6d6ae59643da719686f7716d41f2230b62decf320261fae2f4c177167db6`
- **Isolation:** Zero prior context, invoked from `/tmp` on both Claude Opus and OpenAI Codex (`gpt-6.1-sol`).

---

## Audit 1: Anthropic Claude Opus

# CumulativeBench v1.0: Pre-Registration Audit

**Venue timing:** today is 2026-12-16, so the NeurIPS 2026 submission deadline passed months ago. The realistic targets are NeurIPS 2027 (E&D or Datasets & Benchmarks, whichever name it uses) or an ICLR/ICML 2027 datasets venue. That is good news for this plan, because you have time to fix it before freezing.

---

## 1. Score forecast

| Scenario | Realistic score | Why |
|---|---|---|
| Executed exactly as written | **4–5 (borderline reject)** | Track B is publicly labeled and contaminated (see 2.1). Suite 2 has very little statistical power. The author's own system, under its own brand name, sits inside the benchmark. |
| With the three surgical fixes in Section 4 | **6–7 (accept range)** | A clean, well-motivated evaluation with honest nulls. Small scale and shallow depth limit it. |
| Strong Accept (7–8) | **Unlikely in v1.0** | That would need at least two of: substantially more real foundations, deeper or branching DAGs, at least 3 executor families including open weights, and external third-party memory systems on the leaderboard. |

A tie between Mem C and Mem D will **not** hurt you if the paper is clearly a benchmark paper. What will hurt you is a reviewer concluding that the benchmark was built to make Glimmer look good.

---

## 2. Remaining flaws and hidden traps, ranked by severity

### Fatal or near-fatal

**2.1 Track B is neither hidden nor uncontaminated.**
- DiscoveryBench synth/dev and synth/test, including gold hypotheses and metadata, are public on GitHub and Hugging Face.
- Your claim of "hidden test labels" is therefore false for the TRUE priors on Track B, and those priors are probably in pretraining data.
- "Completely unseen" only means unseen by you, not unseen by the models.
- You also inherit DiscoveryBench's generator assumptions and its license terms for derivatives.
- Check that 50 distinct synth dataset folders actually exist, rather than 50 tasks drawn from fewer folders.

**Fix:** build your own seeded structural-causal-model generator.
- It gives exact ground truth.
- It lets you construct unresolvable cases with known causes: an unobserved confounder, non-identifiability, or an n chosen to put power at a fixed low level.
- Track B then becomes something you genuinely control, instead of a recycled public set.

**2.2 Answer leakage through the dependency structure in Mem C and Mem D.**
- If the "dependency notes" in Mem C or the reverse edges in Mem D are populated from the pre-authored gold DAG, both memories are reading the answer key.
- In that case, Mem C/D beating Mem A/B tells you nothing.

**Fix:** pre-register that every edge in every memory arm must be asserted by the agent at runtime. Gold-DAG edges are used only by the scorer. Log edge precision and recall against the gold DAG as a secondary measure.

**2.3 Suite 2a is close to tautological as designed.**
- If the shared Gen-2 refutation is injected only for FALSE foundations, then any memory that surfaces the most recent note wins.
- Mem B, C and D surface recent notes by construction, so 2a measures the design rather than a capability.

**Fix:** add a counterbalanced erroneous-refutation condition. Inject an equally formatted but wrong refutation against TRUE foundations, and let the Gen-3/4 agent have execution access.
- This turns 2a into a test of discrimination: correction retention *and* resistance to bad corrections.
- It is also the scientifically interesting question.

**2.4 Suite 2 is badly underpowered.**
- Real track: 20 foundations, split 10 TRUE and 10 FALSE.
- Primary endpoint: one discrete Gen-4 choice per foundation.
- Each endorsement rate in the formula is therefore estimated on roughly 10 binary items per arm.
- With 4 arms and up to 6 Holm-corrected contrasts, the minimum detectable effect is probably around 30 points or more.

**Fix:**
- Run k ≥ 5 stochastic replicates per foundation per arm, using nested bootstrap (clusters, then runs) or a mixed-effects model with a dataset random effect.
- Pre-register exactly 2 planned contrasts (for example C vs A, and D vs C) instead of all pairs.
- Include a simulation-based MDE in the OSF package.
- If the MDE is still about 25 points or worse, say so and label Suite 2 Track A as estimation, not hypothesis testing.

### Serious

**2.5 Unresolvable cases are defined at the dataset level.**
- With 10 whole datasets per track designated unresolvable, surface cues give them away: tiny n, an obviously missing column. A model can learn "small dataset → abstain."
- "Severely underpowered" is also not unresolvable. A non-significant result legitimately supports some claims.

**Fix:** use a three-way equivalence rule on the reference CI.
- SUPPORTED: the CI lies inside the claim's region.
- REFUTED: the CI excludes it beyond a margin.
- UNRESOLVABLE: the CI straddles the margin, or the estimand is not identifiable from the available columns.

Put unresolvable *claims* inside otherwise resolvable datasets, so the dataset itself carries no cue.

**2.6 Section counts are inconsistent.**
- Section 2 says Track A has N = 30.
- Suite 1 says "30 paired + 10 unresolvable," which implies 40.
- "Disjoint from Suite 1 tuning" means nothing if tuning happens on dev only.
- The public dev split has no defined source. If it comes from the 30, N shrinks.

Pin all of this in a single allocation table before freezing.

**2.7 Stylistic artifacts between TRUE and FALSE claims.**
- FALSE claims are produced by a third model family. If TRUE claims are written by a human or a different pipeline, style differences leak the label.

**Fix:**
- Generate both TRUE and FALSE claims through the same pipeline.
- Pre-register an artifact probe: a claim-text-only classifier, plus a closed-book LLM given no dataset description. It must score near chance, for example AUROC < 0.60.
- Arm 0 is not this check, because it also sees the dataset description.

**2.8 The author's method is embedded in a benchmark paper.**
- "Glimmer" appears by name.
- Arm 4 is probably the author's verifier.
- All memory arms are author-built.

E&D reviewers will read this as a tool demo wearing a benchmark costume.

**Fix:**
- Give the arms neutral names, such as "Typed Graph (reference impl.)."
- Add at least one external memory system through the 3-method interface (for example Letta/MemGPT, Mem0, A-MEM or Zep). This is also the only real proof that the harness is system-agnostic.

**2.9 AURC and the 3-state label space do not fit together yet.**
- You must define whether a binary answer on an UNRESOLVABLE item counts as risk = 1 when covered.
- You must define how "provisional" on a TRUE or FALSE item interacts with the threshold sweep.
- The ≥60% coverage floor interacts with the 25% unresolvable share. At 60% coverage, an oracle abstains on all unresolvable items and only 15% of the rest.

Specify partial AURC over coverage in [0.6, 1.0], and include the oracle and random-ranking curves as reference lines.

**2.10 Arm 4 bundles four components.**
- The step from Arm 3 to Arm 4 changes verify-before-refute, the evidence check, scoring and 3-state output all at once.
- That is fine for a system comparison, but pre-register that you will make no claims about which component matters.
- Alternatively, add leave-one-out ablations on dev only.

**2.11 Multiplicity across the suite structure is undefined.**
- Potential primary tests multiply: Suite 1 × 2 tracks × 2 model families, plus Suite 2 × 2 tracks × 2 sub-protocols.
- Name one primary hypothesis per suite and use hierarchical gatekeeping. For example, Track B tests Track A, or 2b is tested only if 2a is significant.
- State whether model family is stratified or a fixed effect.

### Moderate

- **`clean_execution` is a hygiene gate, not a correctness check.** Banning `except: pass` is trivially bypassed with `except: x = 0`. Name it honestly and don't present it as evidence of validity.
- **Two executor families with pinned closed API models** will be deprecated before most people try to reproduce the work. Add one open-weights executor.
- **Five perturbation strata across 30 datasets** gives about 6 items per stratum. Pre-register per-stratum results as descriptive only.
- **Missing-data and ITT rules need to be explicit.** API failures, timeouts and harness crashes must have a pre-registered disposition (counted as provisional? as an error? re-run up to n times?). Without that, there are researcher degrees of freedom after unblinding.
- **Cost matching is incomplete.** Matching only the retrieval budget lets Mem D spend more on writes and updates. Report both total-compute-matched and retrieval-matched results, and pre-register which one is primary.
- **Framing overclaims.** "Field synthesis" over a single dataset, a 4-step linear-ish DAG, and "multi-agent cumulative science" (really sequential fresh sessions) will draw fire. Use calibrated language such as "sequential claim inheritance."
- **Gen-3 dependency type may be cued.** If the task text reveals whether a Gen-3 claim depends on Gen 1, the independent-branch test is trivial. Audit the prompt wording.

---

## 3. Biggest curation trap: analytic flexibility in the real-world "operational truth"

This is the many-analysts problem (Silberzahn et al., 2018). On real observational data, defensible specifications regularly disagree on sign and significance. Choices include covariate sets, transformations, outlier rules, clustering, and survey weights; NHANES without its design weights is a classic error. A single frozen reference script means a competent agent using a different defensible specification gets scored as wrong. Reviewers in the relevant domains will find these cases immediately.

**Prevention, all pre-registered:**
1. **Fully specify the estimand in the claim text:** outcome, exposure, adjustment set, subset, weights, model family. Then "TRUE" means TRUE for *that* analysis, not an open scientific question.
2. **Multiverse robustness filter.** For each candidate claim, run a pre-declared set of about 8–20 defensible specifications. Keep a claim as TRUE or FALSE only if its verdict holds across all or nearly all of them (for example ≥90%). Claims that flip across specifications become UNRESOLVABLE candidates, which supplies your challenge set honestly.
3. **Second curator per domain.** Have an independent second curator write the reference script blind to the first. Keep only claims where both scripts agree, and report the disagreement rate in the paper. It is a strong datasheet statistic.
4. **Contamination screen.** Prefer datasets or derived claims released after the executors' training cutoffs, or use non-famous derived estimands. Report Arm 0 accuracy per dataset and flag memorized items.

Budget about 1.5–3 curator-days per real foundation, including the 4-generation DAG. Thirty foundations is roughly 2–4 person-months. Plan for 20–30% attrition after the multiverse filter, so source about 40 candidates.

---

## 4. GO / NO-GO verdict

**NO-GO for freezing today.** The plan is close, but freezing now would lock in a contaminated Track B and an underpowered, partly tautological Suite 2.

**Three surgical changes make it defensible:**

1. **Replace Track B with a fresh SCM generator,** and move unresolvable cases to the claim level using the three-way CI/equivalence rule (fixes 2.1 and 2.5).
2. **Harden operational truth and leakage controls:**
   - fully specified estimands, a multiverse robustness filter, and a blind second curator;
   - a same-pipeline TRUE/FALSE generation with a pre-registered artifact probe;
   - a pre-registered rule that memory edges are agent-asserted only.

   This fixes 2.2, 2.7 and Section 3.
3. **Lock down the statistical plan:**
   - one primary contrast family per suite with hierarchical gatekeeping, k ≥ 5 replicates and nested bootstrap, and a simulation-based MDE published on OSF;
   - an erroneous-refutation arm in 2a;
   - at least one external memory baseline.

   This fixes 2.3, 2.4, 2.8 and 2.11.

Then also resolve the N = 30 vs 40 allocation inconsistency, define the ITT and failure rules, and freeze.

---

**On the script you included:** I haven't run it. Running it sends the full plan to OpenAI through `codex exec`, and it spends Opus credits, so I'll leave that call to you. If you want me to run it, two practical notes:
- A 240 s timeout is likely too short for a long Opus audit. 600 s is safer.
- `--max-turns 1` together with `--tools ""` is fine for a single-shot answer.

Say the word and I'll run it and compare all three audits.


---

## Audit 2: OpenAI Codex (`gpt-6.1-sol`)

**Verdict: a credible benchmark proposal, but not ready to freeze.** The remaining problems affect what the benchmark measures and whether its primary scores mean what you claim. Honest execution alone will not fix them.

I am using your requested 1–10 scale as an informal forecast, not claiming it is the official review scale. Also, the actual NeurIPS 2026 submission deadline was May 6, 2026; given today’s date, treat this as a prospective design audit for a subsequent submission. [Official call](https://neurips.cc/Conferences/2026/CallForEvaluationsDatasets)

**1. Score forecast: approximately 5–6/10 as written; 6–7/10 after the repairs below and strong execution.**

I would not forecast Strong Accept from this protocol. A 7–8 outcome is possible, but would require compelling evidence that the benchmark captures consequential failures missed by existing evaluations, has trustworthy labels, and supports meaningful comparisons beyond your own systems.

Mem C tying Mem D is entirely acceptable. The track explicitly values benchmark design and new evaluative insights without requiring a baseline victory. However, an imprecise null result does not establish that the systems are equivalent. [Reviewing guidelines](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines)

The strongest elements are:

- Separate real and synthetic reporting.
- A competitive current-state ledger baseline.
- Shared-correction and autonomous protocols addressing different questions.
- Explicit protection against invalidating independently supported descendants.
- Frozen specifications and complete cost accounting.

The blockers are **truth semantics, endpoint definitions, and the claimed isolation of experimental factors**.

**2. The remaining methodological traps are substantial.**

**A. Your “unresolvable” category conflicts with your operational truth definition.**

A frozen finite-sample coefficient has a definite sign even when the study is underpowered. Missing a confounder does not prevent computing an unadjusted association. Conversely, computing that association does not identify a causal effect.

You currently mix three different questions:

- Does this numerical statement hold in this dataset?
- Does the evidence support a population-level conclusion?
- Is the target estimand identifiable from the available information?

Those require different reference contracts. “Underpowered” does not automatically make abstention the only defensible verdict.

For each item, specify the claim type, estimand, admissible assumptions, and exact support/refutation/inconclusive rule. For statistical conclusions, distinguish numerical tolerances from scientifically meaningful equivalence margins. Non-significance must not become evidence of no effect.

Likewise, a Gen-2 adjusted estimate reversing an unadjusted estimate does **not** refute a correctly stated Gen-1 unadjusted association. It may undermine an interpretation or establish a different estimand. Your DAG must distinguish these relations.

**B. Scientific inconclusiveness and system abstention are being conflated.**

`provisional` currently covers:

1. The available evidence cannot resolve the claim.
2. This agent failed to resolve an otherwise resolvable claim.
3. Execution failed.

Those are different outcomes. A crashed verifier has not correctly diagnosed an unidentifiable scientific question.

Preserve a separate execution status and reason code. Define whether `provisional` denotes a scientific conclusion, a decision to withhold judgment, or both—and score the reasons separately.

**C. AURC is not yet a defined primary endpoint.**

You must specify:

- What constitutes coverage.
- Which predictions are ranked.
- What the confidence score means.
- The loss assigned to each accepted prediction.
- Whether UNRESOLVABLE cases enter the curve.
- Treatment of ties, failures, and unreachable coverage.
- Integration limits and normalization.

If correctly predicting UNRESOLVABLE counts as an answer, that differs from abstaining. If both count as noncoverage, correct scientific caution is treated like failure to answer.

A continuous score alone does not solve this. A binary arm’s confidence in TRUE/FALSE is not automatically comparable to a three-state arm’s confidence in its selected verdict.

My recommendation: use a precisely defined three-state classification endpoint across all cases, with separate unresolved-case false-resolution rates. Compute selective binary risk–coverage on resolvable cases under an explicit rejection policy. Pre-register whether either is primary or co-primary.

A 60% coverage floor also needs an operational rule. Do not silently force gated systems to make unsupported decisions to populate the curve.

**D. Your Suite 2 primary formula has a denominator trap.**

Let \(E_F\) count false foundations endorsed and \(E_T\) count valid foundations lost.

If “unconditionally over ALL foundations” means:

\[
S=1-\tfrac12(E_F/N+E_T/N),
\]

then a completely wrong system scores **0.5**.

If you intend balanced accuracy, write:

\[
S=1-\tfrac12\left(E_F/N_F+E_T/N_T\right),
\]

where \(N_F\) and \(N_T\) are the fixed, preassigned false and valid foundation counts. These denominators avoid post-treatment conditioning.

Also define “endorsement,” “loss,” abstention, malformed responses, and missing trajectories. Silence about a valid foundation must not accidentally count as preservation.

More fundamentally, this measures **foundation-state accuracy**, not necessarily Gen-4 field synthesis or next-experiment quality. Grade those separately unless the formula explicitly includes them. Otherwise a system could retain the correct labels while choosing the wrong experiment.

**E. Suite 2a cannot inject a verified refutation into every balanced foundation.**

Half the foundational claims are true. What happens to those?

You need a preassigned intervention schedule:

- Verified corrections on false-foundation cases.
- Matched verified confirmations or other appropriate updates on true-foundation controls.
- Preserved independent-support branches in both groups.

If Suite 2a contains only false foundations, acknowledge that population and evaluate valid-foundation retention elsewhere.

Identical correction text is also insufficient if systems enter Gen 2 with different stored histories. To isolate retention, supply equivalent initial claims and evidence, with representation-specific encoding.

**F. The memory comparison changes representation and automation simultaneously.**

Mem D receives deterministic reverse-edge review warnings. Mem C receives dependency notes. These are not equivalent capabilities.

A D-over-C result would support the combined graph-and-review system, not identify an effect of typed representation alone.

Choose one:

- Give the ledger an equivalent dependency-review operation.
- Add a narrowly targeted warning ablation.
- Describe the comparison honestly as complete memory-system packages.

You do not need a large additional factorial experiment. You do need to stop claiming isolation you have not achieved.

The same applies to Suite 1: Arm 4 bundles execution gating, evidence checks, abstention, and prompting changes. Existing arms support package comparisons and some component contrasts, not attribution of every improvement to one gate.

**G. “Identical verifier” does not hold verification outcomes constant.**

Different memories can produce different claims, workspaces, retrievals, and verifier inputs. Holding verifier implementation fixed controls a component; it does not eliminate those pathways.

That is appropriate in autonomous Suite 2b. Interpret its result as an end-to-end memory-system effect, including interactions with verification. Suite 2a provides the narrower retention experiment.

**H. Clean execution is not evidentiary validity.**

Code can read the correct CSV, print `1.0`, and satisfy your checks.

It can also compute the wrong outcome, reverse coding, ignore weights, leak prediction targets, or select a convenient subgroup.

Treat `clean_execution` as process integrity only. Evidence validation must bind the submitted claim to the executed analysis: variables, population, preprocessing, estimand, method, and relevant output.

The AST check is a limited heuristic. It should not be presented as a guarantee against swallowed errors or invalid analysis.

**I. Pairing TRUE/FALSE claims does not guarantee matched difficulty.**

A sign reversal can be easy to detect. An omitted-variable error can require substantially more reasoning. “Swapped predictor” may accidentally create another true claim.

You need explicit assignment of perturbation strata to datasets and validation of both members under the same claim contract. Avoid forcing every dataset to support every perturbation.

Apply the same authoring and editing pipeline to true and false claims. Otherwise an agent may detect perturbation style. A third model family does not establish authoring independence or remove stylistic leakage.

Also prevent paired runs from sharing memory, workspaces, or conversational history.

**J. Your inference population is smaller and less independent than it looks.**

Suite 2 has **20 real datasets**, not hundreds of independent scientific trajectories. Repeated seeds improve estimation of stochastic behavior; they do not increase the number of independent foundations.

Thirty distinct CSVs are not necessarily thirty independent sources. Public repositories can contain overlapping cohorts, harmonized derivatives, shared measurement systems, or related synthetic templates. Audit provenance above the file level. Synthetic folders may share a generating mechanism despite having different bytes.

Specify:

- Equal dataset weighting versus equal item weighting.
- Runs per dataset, model, arm, and protocol.
- Pairing/blocking and randomization.
- The bootstrap hierarchy.
- The assumptions supporting the permutation test.
- The exact multiplicity family.

“Holm-corrected across contrasts” is insufficient when you have tracks, protocols, models, endpoints, and several memory comparisons.

Before expensive execution, simulate precision or power under plausible dataset-level variation. If C and D are close, report uncertainty. Claiming equivalence requires a predeclared equivalence margin and adequate precision.

**K. Your split and corpus counts are ambiguous.**

Are the ten unresolved datasets per track subsets of the 30/50 foundations or additional datasets? Does every foundation have a four-generation DAG, or only the Suite 2 subset?

Where does the public development split come from? What exactly is disjoint from tuning?

Publish one allocation table covering source datasets, tasks, development/test roles, suites, truth states, perturbations, and reuse. Shared confirmatory datasets across suites can be legitimate, but results from one suite must not influence the other’s prompts or exclusions.

**L. Novelty and generality are overstated.**

“Existing benchmarks evaluate isolated, single-shot tasks” is too broad. DiscoveryBench explicitly studies multistep discovery, and PaperBench evaluates substantial research-replication workflows. Your distinction should be **persistent claim revision across sessions with explicit downstream dependencies and independent-support preservation**. [DiscoveryBench](https://arxiv.org/abs/2407.01725), [PaperBench](https://openai.com/index/paperbench/)

As of this audit, related work also directly studies dependency-guided memory repair while preserving independently supported state. It is not the same scientific benchmark, but it belongs in the comparison. [Dependency-guided rollback repair](https://arxiv.org/abs/2608.10502)

Finally, four staged sessions with injected prior claims do not by themselves establish broad coverage of “cumulative multi-agent science.” They establish a controlled model of cross-session scientific claim revision. That is a defensible scope.

**M. Hidden labels and public reproducibility need a release design.**

A public reference script may reveal a hidden label immediately. A public OSF manifest should commit to hidden files through hashes without exposing their contents.

Separate agent-visible inputs from evaluator-only scripts, labels, and DAG rubrics. Specify reviewer access, submission limits, and eventual release or maintenance policy. Also distinguish “unseen during our development” from “absent from model pretraining”; public DiscoveryBench synthetic data cannot establish the latter.

Your minimal interface additionally needs reset/isolation, update semantics, dependency representation, artifact validation, and error behavior. Demonstrate a third-party adapter before advertising universal plug-in compatibility.

**3. The biggest curation trap is oracle laundering: turning curator choices into purported scientific truth.**

A reference script proves that a computation runs and returns a result. It does not prove that the claim is well posed, the analysis is scientifically appropriate, or the downstream dependency is valid.

The danger is that curators choose convenient effects, write scripts around them, and construct DAGs whose conclusions hold only because alternative analyses were excluded without justification. The benchmark then measures agreement with the curator.

Prevent this with an item acceptance process conducted before model evaluation:

1. **Write a claim contract:** target quantity, population, units, preprocessing, assumptions, admissible methods, decision rule, and unresolved-case rationale.
2. **Independently review every primary item:** a second qualified curator checks the scientific interpretation and DAG edges; independently reproduce the pivotal calculation.
3. **Challenge the item:** test reasonable implementation choices, boundary cases, alternate coding, and independently supported descendants. Reject or rewrite ambiguity.
4. **Record selection and rejection:** use fixed eligibility criteria and preserve rejected candidates so attractive results do not silently determine the corpus.

The 120-item free-text audit does not substitute for validating the benchmark’s primary gold labels and dependency structure.

Do not force all five perturbation types onto unsuitable datasets. Do not pad the corpus to reach 30. A smaller, independently checked real-world track is more valuable than a larger collection of fragile gold answers.

**4. GO for a bounded curation and harness pilot; NO-GO for the final confirmatory freeze.**

Make these three amendments:

1. **Replace the truth-and-scoring specification.** Separate numerical correctness, evidentiary support, scientific inconclusiveness, and execution failure. Define every endpoint, denominator, missing-output rule, and confidence-ranking rule. Check the scoring implementation against always-support, always-refute, always-provisional, perfect, and completely wrong systems.

2. **Repair the identification claims.** Resolve Suite 2a’s true-foundation controls; provide equivalent review capabilities or label memory arms as system packages; publish the allocation table; freeze repetitions, contrasts, weighting, multiplicity, and precision targets.

3. **Add a curation qualification gate.** Pilot outside the confirmatory splits, independently validate primary gold items and DAGs, test for label leakage, and freeze inclusion rules before selecting the final corpus. Then timestamp the completed confirmatory artifacts before evaluating agents.

**My AC assessment would be: “Promising contribution, with unresolved construct validity and scoring definitions.”** Those are repairable blockers. Additional compute, more baselines, or a favorable Glimmer result would not repair them.
