# Pre-Registration Plan Audit (2026-12-16): Claude Opus & OpenAI Codex (gpt-6.1-sol)

- **Prompt SHA-256:** `fceff648988b593b6deef1dab8aafc583b48ddf4feabc160c38406ae771a891f`
- **Isolation:** Both models invoked blindly from `/tmp` with zero repo access before launching compute.

---

## Audit 1: Anthropic Claude Opus (Forecast: 5/10 as written → 6–7/10 with fixes)

# Pre-Registration Audit: CumulativeBench / Glimmer

## 1. Score forecast

**Executed as written: about 5 (borderline reject) at D&B, with a range of 4 to 6.** Fixing the issues in §2 could raise it to 6 or 7. A strong accept is unlikely while the paper reads the way it does now.

The core problem is that this is a methods paper presented as a benchmark. All four arms in both suites are variations of your own system, and the headline result is "Glimmer wins." D&B reviewers will ask four questions:

- **What is the released artifact?** You are re-using DiscoveryBench tasks (167 real plus 153 synth). The new contribution would be the FALSE-prior perturbations and the multi-generation dependency chains. The plan barely describes either.
- **Can a third-party system plug in?** Nothing in the plan defines an interface for other memory or verification systems.
- **Is the evidence large enough?** N=100 at 1-hop (probably far fewer effective units, see §2.1) and 15 FALSE foundations in Suite 2 support only very large effects.
- **Is it general?** More than half of the real tasks are meta-science, so "cumulative science" is an overclaim.

## 2. Design flaws and confounds

Ordered by how badly each one damages the paper.

### 2.1 The "untouched" split is probably not untouched (fatal if true)
DiscoveryBench `real/test` tasks share underlying datasets and CSVs, with several queries per dataset. Your dev split contains 72 `real/test` tasks. If any of the 167 "untouched" tasks use the same datasets, then you have already inspected those CSVs, debugged crashes on them, and tuned prompts against their quirks. Your crash-induced refutation finding (9/12 on hard datasets) is exactly the kind of thing that leaks at the dataset level.

- **Re-split by dataset, not by task.** Recount afterwards. The 167 may shrink a lot.
- **Your unit of analysis is the dataset.** If 100 tasks come from about 20 datasets, your effective N is closer to 20 than 100. Cluster-bootstrap at the dataset level. A plain McNemar test treats tasks as independent, which they are not. Use a clustered or stratified alternative, or a GLMM with a dataset random effect.

### 2.2 Arm 3 vs. Arm 4 cannot be distinguished at 1-hop
At 1-hop there are no dependencies, so "typed graph + dependency flagging" has nothing to act on. Any difference between arms 3 and 4 must come from incidental differences in prompt, context format, or retrieval. That is a confound, not a graph effect. Choose one:
- (a) Drop Arm 4 from Suite 1 and save the graph claim for Suite 2.
- (b) Pre-register a predicted null and test equivalence with TOST and a stated margin. This turns the comparison into a sanity check.

### 2.3 The arms are not factorial, so no single mechanism is isolated
Naive Critic and Execution-Gated differ in three ways at once: asymmetric burden of proof, abstention, and the crash→provisional rule. Your own dev finding (75% of false alarms came from crashes) predicts that a one-line rule, "if the script crashed, don't refute," captures most of the gain.
- **Add a `Naive Critic + crash-abstain` arm.** Reviewers will ask for it. If it matches Arm 3, your contribution is that rule, and it is far better to learn that now.
- **Suite 2 has the same problem.** Arm 2 (prose notes, no gate) vs. Arm 4 (graph + gate + compact retrieval) confounds three factors. The claim "typed graph beats plain-text correction" requires **gate + prose notes vs. gate + graph**. Run a 2×2 of {gate, no gate} × {prose notes, typed graph}. Compact retrieval is a third factor; either match context length or ablate it.

### 2.4 Abstention gaming
A 3-state arm can lower its false-alarm rate simply by abstaining more. Comparing false-alarm rates between abstaining and non-abstaining arms is unfair to the baselines. Two fixes:
- Give every arm a `provisional` option, or compare at matched coverage.
- Make **AURC** (area under the risk-coverage curve), or selective risk at fixed coverage levels, the primary Suite 1 metric. Do not use raw rates.
- Pre-register a coverage floor. An arm that abstains on 60% of tasks should not "win."

### 2.5 Construction of FALSE priors is unspecified, which threatens validity
Your results depend heavily on how the false claims are made.
- **Detectability.** Sign flips, swapped variables, and inflated effect sizes vary hugely in how easy they are to catch. Pre-specify a perturbation taxonomy with difficulty strata. Report results per stratum.
- **Generator independence.** Generate the perturbations with a model family that is neither an executor nor the judge.
- **Pairing.** Use a paired design: each task appears with both its TRUE and FALSE prior, counterbalanced across runs. Otherwise task difficulty is confounded with prior truth. At 50/50 unpaired, a few hard datasets landing on one side can drive the whole result.
- **TRUE priors can be wrong too.** DiscoveryBench gold hypotheses come from published papers, and some are fragile under re-analysis. Audit a sample by hand before freezing.

### 2.6 Memorization and closed-book shortcuts
DiscoveryBench and its source papers have been public since 2024. Models may "verify" a prior from memory of the published finding without running any code.
- **Add a closed-book arm:** the model sees the claim plus the dataset description, but cannot execute anything. If it gets high accuracy, your execution-gating story weakens.
- **Log whether verdicts actually depend on execution output.** One check: perturb the data and see whether the verdict flips.

### 2.7 Suite 2: chain construction and selection bias
- **Chain construction.** If Gen 2–4 re-ask the same query, you are measuring repeated re-derivation, not propagation. Each Gen-k task needs a pre-authored downstream question that logically depends on the Gen-1 claim. Freeze these as a dependency DAG before running. This DAG is your real dataset contribution, so release it.
- **Conditioning on a post-treatment variable.** "Errors caught at Gen 2 that resurface at Gen 3–4" conditions on being caught, and the catch rate differs by arm. This is selection bias. Define the primary endpoint unconditionally, e.g. "the Gen-4 field state endorses the false Gen-1 claim (yes/no) per foundation." Report the conditional rebound only as secondary.
- **Power.** With 15 FALSE foundations, an exact sign test needs roughly 12 of 15 discordant pairs in your favor to reach p<0.05 two-sided. Seeds within a foundation are not independent replicates. Run a power analysis now. If the effect you expect is under about 30 percentage points, use 40–60 foundations or more. The synth/dev pool can supply them if you label them as synthetic.
- **Context length as a confound.** Compact retrieval shortens context, and shorter context can raise accuracy on its own. Either match the context budget across arms or report accuracy against tokens.

### 2.8 Domain skew
The real/test pool is 88 meta-science, 46 sociology, 26 humanities, 4 biology, 3 engineering. Biology and engineering together are 7 tasks, which supports no claims at all.
- Stratify sampling.
- Report results per domain.
- Retitle away from implying broad "science."
- Analyze synth/dev separately. It is a different distribution.

### 2.9 Judge independence
"Cross-vendor" does not mean independent, because all vendors share much of their pretraining data. More importantly, **your primary endpoints should not need a judge.** The verdict (supported/refuted/provisional) compared against the known TRUE/FALSE prior is deterministic. Only HMS needs an LLM judge, so make HMS secondary.
- Pin the judge version.
- Human validation on about 100 judgments should be stratified to include `provisional` cases and both executors. Report kappa per stratum, not pooled.

### 2.10 Smaller issues that reviewers will still flag
- **Tuning asymmetry.** You tuned Glimmer's prompts on the dev split. Give the baselines an equal, logged tuning budget on the same split.
- **"Executes cleanly" must be objective:** nonzero exit, exception, timeout, empty or NaN output. Agents that wrap code in `try/except` and print something will otherwise pass.
- **Multiplicity.** You have 2 models × 4 arms × several endpoints. Pre-register one primary endpoint per suite and apply Holm correction to the rest.
- **Dev numbers.** The p=0.0024 and 9/12 results are exploratory. Present them as motivation only, never next to the confirmatory results.
- **Model pinning.** Pin exact model IDs, API dates, temperature, and seeds. "Gemini 3 Flash" alone is not reproducible.
- **Pre-registration.** A local SHA-256 is not a timestamped pre-registration. Post the hash to OSF or AsPredicted. Hash the task IDs, perturbation files, DAGs, prompts, code commit, analysis script, exclusion rules, and stopping rule.
- **Inconsistent arm definition.** "Naive Critic" is defined differently in Suites 1 and 2. Unify the definitions.
- **License.** Check that DiscoveryBench's license permits redistributing derived tasks.

## 3. Suite 3 (Retraction Watch): cut it

Cut it from the main paper. It does not test your thesis and it brings its own validity problems.

- **Memorization.** For pre-cutoff retractions, the model may simply know the paper was retracted, so "screening" turns into recall. Post-cutoff retractions help only partly: the papers predate the cutoff, and preprint discussion or PubPeer threads often predate the formal retraction.
- **Construct mismatch.** Most retractions are for misconduct, plagiarism, image duplication, or authorship disputes. None of these is detectable by re-running analyses. Without data and code there is no execution gate, so your mechanism cannot operate.
- **Too few samples and weak matching.** N=50 with venue/year matching gives very wide CIs and leaves field, team, and topic confounds uncontrolled.
- **Scope cost.** It is a third storyline in a paper that already struggles to land two.

If you insist on keeping it, restrict it to post-cutoff retractions for data or analysis errors where the data are public. Put it in the appendix as exploratory. That leaves maybe 10–20 papers, which is another reason to cut.

Your cuts to Exp 5, Exp 6, and the federation/firewall material are correct.

## 4. Adoption and naming

### What gets a D&B paper adopted
1. **A system-agnostic interface.** Define a small API, e.g. `submit_claim`, `retrieve(context)`, `verdict(claim) -> {supported, refuted, provisional}`, so any memory or verifier system can plug in. Glimmer becomes one baseline among several, not the protagonist. This is the main missing ingredient, and it turns the paper from a system demo into a benchmark.
2. **One headline number.** For example, Gen-4 Balanced Field Truth, or AURC at 1-hop. Leaderboards need a single sortable column.
3. **A hidden test split** with a submission server, plus a public dev split. This also protects against the contamination you are worried about.
4. **Cheap and reproducible:** `pip install` plus a Docker execution sandbox, a reported dollar cost per full run, and a "lite" subset that costs under $20.
5. **Datasheet and Croissant metadata,** which D&B requires.

### Name
"CumulativeBench" is generic, and "EpistemicCascadeBench" is a mouthful. Since the failure you uniquely measure is rebound, name it after that:

- **ReboundBench**, or
- **CASCADE**, with an acronym you can actually expand (e.g. "Claims Adjudicated Across Successive Agent Generations"). Check for name collisions before committing.

Keep "Glimmer" as the name of your reference system and leave it out of the benchmark name.

## 5. Pre-execution checklist (before `glimmer prereg`)

1. **Re-split at the dataset level.** Verify that no dataset in the confirmatory split overlaps with dev. Recount the clusters. Set the dataset as the bootstrap and inference unit, and recompute power from the effective N.
2. **Make the arms factorial.** Add `Naive + crash-abstain` to Suite 1, and run the {gate, no gate} × {prose notes, graph} 2×2 in Suite 2. Drop Arm 4 from Suite 1 or pre-register it as an equivalence test. Give every arm abstention, or evaluate at matched coverage with AURC as primary.
3. **Freeze the data generation.** This means paired TRUE/FALSE priors per task, a perturbation taxonomy with difficulty strata, a perturbation generator from a non-executor family, a pre-authored Gen-1→4 dependency DAG per foundation, and a closed-book arm.
4. **Lock the statistics.** One judge-free primary endpoint per suite. Define rebound unconditionally. Specify a minimum detectable effect and the resulting N (expect about 40–60 foundations), Holm correction for secondaries, and pinned model IDs, temperatures, and seeds.
5. **Make the pre-registration real and fair.** Post an OSF timestamp of a hash covering the commit, prompts, task IDs, perturbations, DAGs, analysis script, exclusion rules, and stopping rule. Give baselines an equal, logged dev-split tuning budget. Pin an objective "clean execution" definition in code.

---

## About the script you included

I answered the audit directly and did **not** run the script. Before you run it, note the following:

- **External data sharing.** `codex exec` sends the full plan to OpenAI. That is fine if intended, but this is unpublished pre-registration material.
- **Timeout.** `timeout=180` is likely too short for Opus writing a long audit. `subprocess.TimeoutExpired` is not caught, so `f.result()` will raise, and that run writes no output file. Wrap each call in `try/except subprocess.TimeoutExpired` and raise the timeout to around 600s.
- **Stale output.** `run_codex` reports the size of any existing `/tmp/plan_audit_codex.md`. A stale file from a previous run would look like success. Delete it first.

I can apply those fixes and run it, then diff the three audits (mine, the headless Opus run, and Codex) if you want.


---

## Audit 2: OpenAI Codex `gpt-6.1-sol` (Forecast: 4–5/10 as written → 6–7/10 with fixes)

**My forecast: 4–5/10 as written—reject to borderline.** Clean execution would not fix the design’s identification problems. With the changes below, **6–7/10 is plausible**. A strong accept would require convincing evidence that this is a reusable evaluation of cumulative scientific reasoning, with conclusions that survive strong, inexpensive baselines.

The likely rejection sentence is:

> “The benchmark combines verification, abstention, retrieval, and memory interventions, then attributes improvements to structured claim memory; its small, dependent evaluation set and insufficiently specified cascade construction do not support that attribution.”

One venue correction: NeurIPS renamed Datasets & Benchmarks to **Evaluations & Datasets** in 2026. ICLR’s 2026 call lists datasets and benchmarks as a subject area, rather than a corresponding dedicated track. Use the actual target-year rules. NeurIPS explicitly evaluates the validity and usefulness of the evaluative claims—not merely whether a dataset or harness exists. [NeurIPS criteria](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines), [ICLR call](https://iclr.cc/Conferences/2026/CallForPapers)

**1. Your central contribution is not yet isolated.**

**Suite 1, arm 3 versus arm 4:** At one hop, with one prior and no subsequent reuse, persistent memory has little opportunity to matter. Any difference could arise from serialization, additional instructions, retrieval, or extra processing. Treat Suite 1 as a test of **adjudication policy**, with graph serialization as a secondary control. Do not interpret it as evidence for cumulative graph memory.

**Suite 2 is missing its most important baseline:** an execution-gated, three-state verifier backed by a **plain-text current-state ledger**, with the same evidence, dependency warnings, and retrieval budget as Glimmer.

Your warning-header baseline controls whether a correction is visible. It does not control whether agents receive a compact, current, dependency-aware summary. Beating an accumulating archive does not establish that typed graphs are necessary.

A defensible four-arm Suite 2 would be:

| Arm | Verification policy | Memory |
|---|---|---|
| A | Common execution-gated verifier | Append-only archive |
| B | Same | Archive with correction headers |
| C | Same | Updated plain-text claim ledger |
| D | Same | Typed claim/dependency graph |

All four should receive identical evidence opportunities. Compare C versus D with matched retrieval information and budgets to test representation. Separately evaluate the full operational pipelines if you want to measure systems benefits.

The naive critic belongs in Suite 1. Keeping it in Suite 2 at the expense of C leaves the core claim unanswered.

Also distinguish two questions:

- **End-to-end efficacy:** Can the system discover errors and prevent their later reuse?
- **Correction retention:** Given the same correction, does memory prevent later reuse?

Use a controlled correction-injection condition for the second question. Otherwise, different Gen-2 discoveries create different downstream starting points.

**2. “Untouched” is currently overstated.**

Your arithmetic is consistent with DiscoveryBench’s documented 239 real test tasks. But those are **question IDs**, not necessarily independent datasets or papers. [Maintainer clarification](https://github.com/allenai/discoverybench/issues/15)

You need to establish:

- Whether any remaining task shares a CSV, underlying cohort, paper, or near-duplicate question with the diagnostic 97.
- Whether benchmark-building agents or authors have previously accessed remaining answers, workflows, or source papers.
- Whether Suite 1 and Suite 2 overlap at the dataset level.
- Whether synthetic tasks reuse generators or templates seen during development.

A cryptographic hash freezes a manifest; it does not prove historical noninspection or absence of model-training contamination. Claim **author-held-out evaluation**, with an access audit and explicit limitations—not “ZERO contamination.”

There is also a construction paradox: you must inspect enough of a task to create validated true/false claims and downstream questions. Separate this curation from system development, ideally through independent curators operating under frozen rules. Record what was inspected, by whom, and when.

Finally, 153 synthetic tasks appear in your sample inventory but nowhere in the execution plan. Either specify their separate purpose and analysis now or remove them from the advertised confirmatory sample.

**3. The domain distribution limits your scope severely.**

Meta science supplies 88/167 tasks, approximately 53%. Biology and engineering together supply seven.

You cannot support broad claims about “multi-agent science” from this distribution. Adding synthetic domains does not repair the real-data imbalance.

Pre-register:

- The population your main estimate represents.
- Sample-weighted and domain-stratified reporting.
- A macro-average only with explicit acknowledgment that tiny domains yield unstable estimates.
- Separate real and synthetic results.

Do not claim meaningful biology or engineering comparisons from three or four tasks. Prefer a narrower title or add genuinely independent source datasets.

**4. Your truth labels need an operational definition.**

A published result is not automatically true. A DiscoveryBench answer is not an exhaustive catalog of valid findings. Failure to reproduce a result is not automatically refutation.

Define truth as something auditable, for example:

> “Whether a specified statistical claim is supported under a frozen dataset, estimand, analysis specification, and numerical tolerance.”

Every foundation needs an evidence packet containing the claim, scope, reference analysis, expected result, permissible alternatives, and independent validation.

Further traps:

- **Non-significance is not evidence of absence.** Specify equivalence margins or another appropriate falsification criterion.
- False claims need multiple realistic mechanisms: sign errors, subgroup reversal, confounding, leakage, incorrect denominators, and unsupported causal interpretation—not just flipped signs.
- Match true and false priors for length, confidence, formatting, citations, and difficulty. Otherwise agents can classify the corruption style.
- If different tasks receive true and false labels, task difficulty is confounded with truth condition. Prefer matched variants where feasible, keeping variants in the same statistical cluster.
- Include genuinely unresolved cases, at least as a challenge set. A world containing only objectively true and false claims incompletely evaluates appropriate abstention.

**5. Execution success is not scientific validity.**

A clean exit can still analyze the wrong variable, silently drop observations, fit the wrong model, or read stale output.

Your gate needs evidence checks: correct inputs, substantive computation, artifact freshness, required outputs, and alignment between the result and the claim. Log attempted verdicts and policy-enforced verdicts separately.

Also, why is the evidence burden asymmetric? Unsupported acceptance can propagate errors just as unsupported refutation can destroy valid work. Require evidence for both decisive labels, with different thresholds only if you explicitly justify the loss asymmetry.

The rule “crash ⇒ provisional” will mechanically reduce crash-associated refutations. That is a policy guarantee, not an empirical discovery. The empirical question is whether it improves useful scientific output under a fixed budget.

Your dev claim should likewise be **“crash-associated refutations,”** unless you have an intervention establishing that crashes caused the verdicts. Nine of twelve errors is a descriptive fraction, not causal identification.

**6. Suite 2 needs actual cumulative tasks, not four repetitions.**

Freeze a generation-specific task graph before running. For example:

- Gen 1: estimate a foundational association.
- Gen 2: test robustness or a proposed mechanism.
- Gen 3: evaluate a downstream prediction that may depend on the foundation.
- Gen 4: synthesize evidence and choose a consequential follow-up analysis.

Each step needs fresh work, a hidden grading specification, and a reason prior claims matter. Repeatedly asking whether the same statement is true measures repeated adjudication.

Avoid making every successor explicitly require the contaminated result: that forces propagation. Include independent branches and opportunities to recover through new evidence.

Define dependency semantics. A refuted premise should trigger reassessment; it does not logically falsify every descendant. Descendants may have alternative support. Include such cases, plus corrected claims that can legitimately become supported again.

Finally, specify the multi-agent structure: fresh agents per generation, retained state, role assignments, communication, and shared tools. A single persistent agent receiving four prompts is a different setting from independent laboratories exchanging papers.

**7. Your statistical plan overstates the available information.**

Thirty foundations with 15 false and 15 true means:

- False-branch endpoints have **at most 15 foundation-level units**.
- Valid-science endpoints have **at most 15**.
- Shared datasets can reduce independence further.
- Repeated runs improve estimation within foundations; they do not create new scientific foundations.

For perspective, with zero observed failures among 15 independent foundations, a one-sided 95% binomial upper bound is approximately **18%**. That is weak evidence for reliable prevention.

Before choosing sample sizes, simulate power using plausible paired effects, discordance, dataset clustering, and run variance. If you cannot expand the independent sample, state that only large effects are detectable.

Other required corrections:

- Ordinary McNemar tests do not handle correlated questions sharing datasets or repeated trajectories. Use paired inference respecting the highest relevant independent cluster; pre-specify the method and assumptions.
- Bootstrap whole clusters while retaining paired arms and trajectories. Few clusters make ordinary bootstrap intervals unreliable.
- Name one primary contrast and one primary endpoint per suite. Your present list creates substantial multiplicity across arms, generations, models, and metrics.
- Pre-register multiplicity control, exclusions, retry rules, stopping rules, and missing-output treatment.
- Do not silently drop crashes or trajectories that stop producing claims.

Most importantly, **rebound conditional on an earlier refutation is a post-treatment-selected comparison**: each arm may refute different foundations. Report unconditional final false-claim endorsement over all false foundations as a primary outcome. Use the controlled correction condition to identify retention.

“Balanced Field Truth” needs an exact formula. Until then, it is a label, not a metric.

**8. Your proposed curves do not yet exist mathematically.**

Four fixed policies produce four operating points—not a sensitivity–specificity frontier.

A frontier requires a frozen threshold family or another specified operating-parameter sweep. Risk–coverage curves require a confidence or evidence score, a selection rule, and treatment of ties. Choose these on development data.

For each true/false condition, report all three output probabilities: supported, refuted, and provisional. Otherwise abstention can hide failures.

Pre-register:

- How provisional claims affect propagation and preservation.
- Error at specified coverage levels, or coverage at specified risk.
- Treatment of zero coverage, where selective error is undefined.
- A useful-output requirement so “abstain on everything” cannot win.

HMS should be secondary. DiscoveryBench’s evaluator uses model-based semantic hypothesis matching; semantic resemblance is not evidence that an analysis is correct. [Evaluation implementation](https://github.com/allenai/discoverybench/blob/main/eval/new_eval.py)

Replace decorative CI ellipses with paired effect estimates and intervals unless you actually estimate the joint uncertainty region.

**9. Cross-vendor judging is not independent ground truth.**

Different vendors do not guarantee independent errors. Models can share training material, conventions, and stylistic preferences.

Use executable reference checks wherever possible. For judgment-dependent outcomes:

- Hide arm names, graph formatting, model identity, and expected winner.
- Normalize output presentation.
- Have at least two qualified humans independently label the validation subset, with adjudication.
- Sample across domains, truth labels, arms, generations, and decision states.
- Include a random sample alongside targeted disagreements; use sampling weights when estimating population error.
- Report class-specific judge errors and uncertainty, not only Cohen’s kappa.

One hundred judgments spread across the full design will be thin. Size validation around the precision required for the conclusions.

Pin executor and judge versions. Two families provide two replications, not a basis for estimating general performance across model families.

**10. Budget matching needs a complete accounting rule.**

Count every agent call, verifier pass, graph update, retrieval operation, retry, and summarization step. Identical nominal step limits can conceal very different computation.

Run comparisons under explicit total budgets and report realized cost, latency, and tokens. Count all generations—not just Gen-4 prompt length. A compact final context may have been purchased through substantial earlier computation.

Also randomize or interleave execution order to reduce API-time effects, isolate filesystem and memory across arms, and freeze dependency versions and timeout behavior.

**Suite 3: CUT.**

The decisive flaw is **construct validity**, not just memorization.

Retraction status is an administrative publication outcome. It does not establish whether a specific scientific claim is false. A non-retracted control is not certified valid science. Retractions may involve issues that cannot be detected from the supplied paper or reproduced analysis.

Crossref documents retractions, corrections, expressions of concern, reinstatements, and retraction reasons. These fields require careful interpretation; do not assume an `is-retracted` flag constitutes claim-level truth. [Crossref documentation](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/)

Post-cutoff retractions reduce one leakage channel only when the actual model snapshot and information access are controlled. They do not solve earlier public allegations, unknown training updates, title recognition, retraction watermarks, or unavailable evidence.

A 50:50 case-control sample also cannot directly establish deployment precision at realistic retraction prevalence.

This would become a different paper about predicting or retrieving retraction status. It would distract from cumulative claim memory. Cut it, along with the RNG guard, width scaling, and product-feature lists.

**For adoption, use “CumulativeBench.”**

Suggested title:

> **CumulativeBench: Evaluating Error Correction and Claim Reuse in Scientific Agents**

“EpistemicCascadeBench” is harder to remember, and the current subtitle bundles too many claims.

The exact missing ingredient is **a system-independent, executable specification of cumulative scientific tasks with validated claim dependencies and evidence-grounded scoring**.

Release a harness that accepts arbitrary agents and memory systems, includes strong simple baselines, runs a cheap smoke test, and exports complete trajectories. Supply public development tasks, protected evaluation labels, versioned manifests, licensing documentation, and a maintenance policy. A leaderboard should show false endorsement, wrongful refutation, useful completion, and cost together; a single opaque score invites gaming.

The contribution must remain useful if the plain-text ledger ties Glimmer. NeurIPS currently requires code availability at submission for reusable executable artifacts. [Submission policy](https://neurips.cc/Conferences/2026/CallForEvaluationsDatasets)

**Exactly five fixes before `glimmer prereg`:**

1. **Freeze the evaluation population and audit exposure.** Group by dataset/paper/cohort; remove development overlap; allocate suites explicitly; specify the synthetic evaluation and domain scope; document curation access.
2. **Replace the causal arm design.** Make Suite 1 about verification policy. In Suite 2, hold verification constant and add the updated plain-text ledger. Include a shared-correction condition to isolate memory retention.
3. **Finalize gold evidence and cumulative tasks.** Validate true/false priors, downstream queries, dependency semantics, alternative support, and scoring tolerances independently. Keep unresolved cases explicit.
4. **Freeze and power the statistical protocol.** Specify primary contrasts, outcome denominators, coverage rules, independent clusters, repeats, multiplicity, failures, and meaningful effect sizes. Increase foundations if power is inadequate.
5. **Validate the complete harness on development data.** Pin environments and models; audit budgets and arm isolation; blind and validate judging; test trivial baselines; archive code, prompts, manifests, and analysis scripts. Cut Suite 3 before registration.

**Do not launch the current plan.** Its largest risk is spending compute to obtain a positive result that still cannot distinguish graph memory from better verification, more visible corrections, or better retrieval.
