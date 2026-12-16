# Blind Zero-Context Dual-Vendor Peer Reviews (2026-12-16)

- **Target Draft:** `docs/paper-v09-draft.md` (commit `35ebae7` / merged `6a4b05c`)
- **Prompt SHA-256:** `53530af53caf7cdddac3bafda12ef71e447e84551f232ca04cd371a748cc3737`
- **Isolation:** Both models invoked from `/tmp` with zero repo context.

---

## Review 1: OpenAI Codex (3/10, Confidence 4/5)

**1. OVERALL VERDICT**

**Reject / Low-Impact Project, as submitted. Score: 3/10. Confidence: 4/5.**

The problem matters, and the software could be useful. But the manuscript claims a scientific breakthrough that its experiments do not establish. It conflates structural validity with scientific validity, bundles several interventions without identifying their individual effects, and generalizes from small simulations to field-wide epistemic reliability.

This assessment covers the supplied text; the figures, code, and execution traces were not available for inspection.

**2. IS THIS ACTUALLY NOVEL OR JUST ENGINEERING GLUE?**

**Mostly established engineering assembled around a potentially valuable empirical question.**

YAML schemas, hashes, dependency traversal, invalidation, provenance records, AST checks, and git workflows are useful infrastructure. They are not individually scientific contributions. Structured scientific assertions, assessments, and provenance also substantially predate Glimmer; the related-work treatment understates this history. See, for example, the [unified nanopublication model](https://arxiv.org/abs/2006.06348).

The defensible contribution would be:

> **Under fallible scientific execution, how should persistent claim memory combine verification, abstention, and correction propagation to minimize downstream error?**

That is a worthwhile systems research question. The observation that aggressive review reduces false acceptance while increasing false rejection is useful. Establishing that execution-gated, persistent correction improves this tradeoff would be publishable.

But **three-state decision making is not newly discovered here**, and no theorem establishes that a graph—or this particular gate—is mathematically required. A relational database with status fields could implement the same policy. The paper must establish the contribution of the policy and memory semantics separately from their file format.

**3. FATAL OR SERIOUS METHODOLOGICAL FLAWS**

1. **The main held-out result contradicts the headline.** On 72 test tasks, two-stage Glimmer has **64.3% balanced epistemic accuracy versus 68.8% for static prose**, and preserves **50.0% versus 73.3%** of true claims. Its HMS advantage is only **0.034**, without a reported paired uncertainty estimate. The execution-gated version reaches **0.433 versus 0.397**, but still does not demonstrate an unambiguous sensitivity–specificity improvement. “Breaks the frontier” is unsupported.

2. **The experiments do not isolate the graph’s causal contribution.** Glimmer changes prompts, adjudication, execution requirements, memory representation, retrieval, and correction handling simultaneously. Where is **static prose plus identical adjudication and a persistent correction ledger**? Where is a **flat claim table with identical states and retrieval budgets**? Zero downstream warnings from a baseline lacking a warning mechanism is a feature comparison, not scientific evidence of superiority. Clarify whether “AgentRxiv” denotes the actual system or your simplified implementation.

3. **The apparent sample sizes overstate independent evidence.** The 144 cascade “papers” include seeded foundations and repeated descendants of a small number of claims; they are not 144 independent scientific tests. Zero error survival rests on very few false foundations. Experiment 6 has only **12 task clusters**; overlapping combinatorial subsets do not create independent replications. Repeated seeds, cluster-aware intervals, and explicit aggregation rules are essential. Pooling development and test results also weakens the confirmatory story.

4. **The field audit uses its own adjudicator as ground truth.** “Tier 2 cleared 17 flags” does not establish that 17 flags were false. Likewise, six retained concerns are not six independently confirmed scientific defects. You need blinded domain experts and review of unflagged papers to estimate missed defects. “1,550 citations protected” measures neither affected claims nor prevented harm. A symbolic identity can verify an equation without establishing that the criticized paper made the alleged conceptual mistake.

5. **Several universal claims exceed the tests.** Eight width settings are not needed to see the issue: **four widths cannot establish \(O(1)\)** context growth. A \(1/N\) reference curve needs a matched selection rule, outcome definition, and assumptions; majority voting, any-error aggregation, and best-of-\(N\) selection behave differently. The cited [autoresearch work](https://masterzhou1.github.io/publications/) describes a performance edge, which cannot simply be equated with your binary false-propagation rate. Likewise, 80 scripts do not establish universal RNG immunity. Hashes prove artifact consistency; `exit 0` proves process completion. Neither proves valid science.

6. **Evaluation independence and leakage controls are insufficiently specified.** Cross-vendor grading reduces one source of bias; it does not “eliminate self-grading bias.” Published benchmark hypotheses may be familiar to both models, and HMS measures agreement with a reference, not independently established truth. Explain prior construction, author access to test results, evaluator masking, human agreement, and whether the v2 intervention was evaluated on fresh tasks after being designed from the same 72-task failures.

**4. WHAT ACTUALLY IMPRESSED YOU, IF ANYTHING?**

Three things deserve attention:

- **The failed-execution diagnosis:** 9/12 false alarms coinciding with crashed Stage-2 scripts is a concrete, actionable failure mode. The controlled follow-up is the strongest candidate for the paper’s central result, although post-hoc subgroup precision alone is not causal evidence.
- **The measured cost of aggressive skepticism:** The paired false-acceptance reduction and true-preservation loss expose an important failure of scientific reviewer agents. This is more compelling than the broad “epistemic immunity” framing.
- **The correction-retrieval mechanism:** Old false premises resurfacing after an intervening correction is plausible and operationally important. Persistent correction state is worth testing rigorously.

These support a focused paper on **reliable correction under execution failures**, not the current claim of preventing scientific error cascades generally.

**5. PRESENTATION, NAMING & FIGURE AFFORDANCE**

The draft reads like a growing product release announcement. Six experiments, nine invariants, three tiers, two stages, three states, preregistration, federation, and RNG forensics compete for the central contribution.

“Glimmer 1-stage versus 2-stage” hides what changes. Use descriptive experimental names: **direct audit**, **adjudicated audit**, **execution-gated adjudication**, and **persistent correction memory**. Explain separately how stages differ from audit tiers.

The missing opening visual is **one worked claim lifecycle**:

> Dataset → executed analysis → claim → downstream manuscript; a challenge triggers verification, then support, refutation, or abstention; affected dependents receive review warnings.

Show which transitions are deterministic and which require scientific judgment. Also distinguish **“depends on a refuted premise”** from **“is itself false”**: citation alone does not justify transitive falsification.

Replace the repeated percentage-heavy graphics with one risk–coverage plot and one cascade plot with uncertainty. Fix the stale experiment counts and conflicting model descriptions. Remove “proves,” “laws,” “immunity,” and “eliminates” unless justified.

**6. THE 3 HIGHEST-LEVERAGE CHANGES**

1. **Run one decisive, matched experiment on fresh tasks.** Compare flat claim memory versus graph memory, crossed with direct versus execution-gated adjudication; give every arm identical correction access, models, and budgets. Use repeated seeds, a second executor model, paired cluster-aware intervals, and explicit abstention coverage. Predeclare the primary endpoint.

2. **Replace self-adjudicated impact claims with independent validation.** Have blinded domain experts review all 23 flags plus a random unflagged sample. For cascades, increase independent foundations rather than generating more descendants. Report false acceptance, false rejection, abstention, and downstream recovery separately.

3. **Narrow the paper aggressively.** Center execution failures, abstention, and persistent correction. Move RNG detection, federation, and the inadequately supported scaling-law experiment to separate work or supplementary material. A defensible title is **“Execution-Gated Claim Memory for Cumulative Scientific Agents.”**

**Two weeks cannot make this an undeniable high-impact paper. They can produce a substantially more credible, focused submission.** If the matched controls erase the advantage, pivot to an infrastructure/resource contribution and report that outcome honestly.

---

## Review 2: Anthropic Claude Opus (3/10, Confidence 4/5)

# Area Chair Review: *Living Research-Object Knowledge Graphs…* (Glimmer v0.9.1)

## 1. Overall Verdict

**Reject at main track (Borderline Reject at best).**
- **Score:** 3/10
- **Confidence:** 4/5

There is a real, publishable idea in here. It is buried under six under-powered experiments, self-designed metrics, a post-hoc ablation run on the "held-out" split, and an abstract that consistently states more than the tables support. As written it reads like a strong workshop paper or a good project README. It does not yet read like a NeurIPS paper.

## 2. Novel or Engineering Glue?

**Mostly glue.** These parts are standard engineering presented as contributions:

- **Typed YAML/Markdown nodes, SHA-256 hashes, referential-integrity checks and orphan detection.** This is a linter over a git repo.
- **`glimmer impact`.** Reverse-graph reachability in O(|V|+|E|) is a BFS. Dependency-directed invalidation of beliefs is **Truth Maintenance Systems (Doyle, 1979; de Kleer's ATMS, 1986)**. Build systems (Make/Bazel) and provenance systems (PROV, RO-Crate, nanopublications, ORKG) do the same. The absence of TMS from related work is the single most damaging omission. Missing citation-stance work (scite.ai, Retraction Watch-based cascade studies) is a close second.
- **`prereg`, firewall YAML, public/private federation, and the RFC-009 linter.** These are product features, not science.
- **The RNG guard.** An AST check for `np.random` in scripts is a grep with extra steps.

**What is genuinely conceptual (and could carry a paper):**

1. **Verification in cumulative agent science is a sensitivity/specificity trade-off.** Naive skepticism destroys valid findings at a measurable, significant rate. This framing is useful and under-discussed.
2. **Execution-gated, three-state verdicts.** "No clean execution, no refutation; abstain instead." The forensic finding that 9/12 false alarms came from crashed Stage-2 scripts is the most interesting mechanistic result in the paper.
3. **Error rebound in static archives.** Errors caught at Gen-2 re-enter at Gen-3/4 because the archive never records the refutation. This is a crisp, intuitive phenomenon, if it holds up at scale.

None of these requires most of the infrastructure described in §3.

## 3. Fatal or Serious Methodological Flaws

**(a) The flagship method does not beat the baseline on held-out data.**
- On `real/test` (N=72), 2-Stage vs AgentRxiv is:
  - false propagation 9/42 vs 14/42,
  - true preservation 15/30 vs 22/30,
  - **balanced accuracy 64.3% vs 68.8%, so 2-Stage is worse.**
- Pooled balanced accuracy: 67.9% vs 69.6%, again worse.
- The HMS "win" (0.431 vs 0.397) sits inside fully overlapping CIs ([.336,.527] vs [.309,.487]).
- Both significant McNemar tests compare **1-Stage** to AgentRxiv. The method you are selling has no significance test against the main baseline.
- The train-split result (78.3% BEA) did not replicate on held-out data. A reviewer will call this design overfit to `real/train` traces.

**(b) Test-set contamination in the v2 ablation.**
- `glimmer_2stage_v2` was designed *after* inspecting failure traces on the same 72 `real/test` tasks, then evaluated on those same 72 tasks. That split is no longer held out.
- The v2 false-alarm rate (23.3%) is compared to 1-Stage (56.7%) rather than AgentRxiv (16.7%). Against the real baseline, v2 is still worse on false alarms.
- The three-state result reports no **abstention rate or coverage**. An abstaining system trivially lowers both error types; without coverage the numbers are uninterpretable.
- "Mathematically required" is asserted with no mathematics.

**(c) Exp 3's headline is six items per cell.**
- "0% vs 50% error survival" is **0/6 vs 3/6**, and "100% vs 50% preserved" is **6/6 vs 3/6**. Fisher's exact p is about 0.18 for each.
- There is one run, no seeds, and no CIs.
- The "2.0× context" figure uses 1-Stage (1,921) as the denominator. Against AgentRxiv (1,676) it is 1.8×.
- 1-Stage shows "0 downstream auto-flagged" here but 28/98 in Exp 2. Either the arm differs between experiments or there is a bug.

**(d) Confounded comparisons: graph vs prompt vs verification.**
- Glimmer arms receive explicit falsification instructions plus execution, so it is impossible to tell what the *graph* contributes. Missing ablations:
  1. A single coding agent with the same asymmetric verification prompt and no graph. Exp 1 says this is your strongest agent.
  2. AgentRxiv plus prose retraction notes ("this preprint was refuted by X"). This is the fair test of whether *typed state* matters versus *any* recorded refutation.
  3. Gate with no persistent state, and persistent state with no gate.
- The "Downstream Auto-Flagged" column counts flags, not *correct* flags. It is zero for baselines by construction.

**(e) Circular and self-designed metrics, especially in Exp 4 and 5.**
- **Exp 4 has no ground truth.** A "false alarm" is whatever Tier 2 clears, so "74% of AI flags are false alarms" means one LLM disagreed with another 17/23 times.
- **The evaluation cases appear in the method.** The §3.2 adjudicator spec lists "small N in an inherently scarce astrophysical sample" and "restating the authors' own limitation" as things to clear. Those are exactly the showcased Exp 4 clearances (Gültekin N=30, Geerligs). That is leakage from evaluation into method design.
- **The headline scale is inflated.** "499-paper audit" is metadata ingestion; LLM screening covered 40 papers.
- **Exp 5 compares a source-code check to a data-only check.** Of course the method that sees the script wins. It runs on 80 scripts the authors wrote and is evaded by any non-`np.random` source, hard-coded values, or a spreadsheet.

**(f) Exp 6's "scaling law" is true by construction and under-specified.**
- Concatenating N prose summaries is O(N) and a fixed graph summary is O(1) by definition. That is not a finding.
- The "1/N ideal" assumes oracle best-of-N selection, but the paper never states what aggregation rule a width-N oracle-free arm uses. Majority vote? Any-wrong?
- With 12 tasks, the striping in Panel c just restates that task difficulty dominates.

**Also flagged by any careful reviewer:**
- **No human validation of the grader.** A single LLM (Claude Sonnet) is the HMS judge with no human-agreement check.
- **Single executor model.** The protocol says `gemini-3-flash-preview`, but Limitations says "Gemini 2.5 Flash/Pro".
- **Stale text.** Limitations still says Exps 1–3 use N=25. The Discussion says "four experiments" against six. The contributions list stops at Exp 4.
- **Cherry-picking.** The single `nls_bmi_raw` HMS=1.00 anecdote in Exp 1.
- **Days-old, non-archival motivation.** Four motivating references are blog posts or statements dated 0–4 days before today (Dec 12–16, 2026). I cannot verify them, and reviewers will read the framing as bandwagoning.

## 4. What Actually Impressed Me

1. **The honest negative result (Exp 1).** Reporting that your system loses on isolated tasks builds credibility and defines scope well.
2. **The naive-auditor collapse.** True-claim preservation drops from 72.5% to 40.0% (p=0.0024, N=97, paired). This is the most statistically solid result in the paper, and it matters to everyone building "critic" agents.
3. **The crash-to-false-refutation forensic.** 75% of false alarms came from failed executions, and clean-exit refutation precision was 85.7%. This is mechanistic, actionable, and generalizes beyond Glimmer. It needs a fresh-split replication.
4. **Error rebound as a phenomenon.** The 17% → 33% → 50% trajectory in static archives is compelling *qualitatively*. If it survives 10× the sample, it is your paper.
5. **Exp 4b's qualitative point.** Full-text escalation both deepens flags (AlphaSim) and retracts unfair ones (EGB v3). It is good as a case study, not as evidence.

**Caution on 4b:** The M87 item "confirms symbolically" that the event horizon is smaller than the photon-capture shadow. That is textbook GR, not a defect in the paper. An astrophysics reviewer will read it as the pipeline confabulating significance. Naming real papers, labs (the Baker/IPD reference), and authors as flawed on LLM-confirmed evidence also carries reputational and legal risk. Get domain-expert sign-off or anonymize.

## 5. Presentation, Naming and Figure Affordance

**Naming problems:**
- **"Glimmer 1-Stage" is a strawman carrying your system's name.** The worst-performing, false-alarm-collapsing arm is called "Glimmer", which muddies every table. Call it *Naive Critic*. Call the method *Glimmer*, and *Glimmer-NoAbstain* where needed.
- **Too many inconsistent terms.** "RO-KG" in the title becomes "RO-KB" in the body. The paper also coins "epistemic immunity", "blast radius", "Blacklight mode", "stall-refresh", "RFC-009" and "provisional-abstained". Each coined term costs reader attention. Keep at most two.
- **The title overclaims.** "Prevent" is not supported by six-item cells and an inferior held-out BEA.

**Story arc:** Six experiments across four unrelated threads (cascade verification, literature auditing, RNG forensics, width scaling) is a kitchen sink. A cold reader cannot tell whether Glimmer is a knowledge graph, an auditing tool, a provenance linter, or a scaling-law study. The abstract is a wall of bolded numbers, and the reader has no picture of what anything is.

**Missing figures:**
- **Figure 1 (needed):** a two-panel schematic.
  - *Left:* a static archive. Gen-1 false paper → Gen-2 refutes it → Gen-3 re-retrieves the stale preprint → error rebounds.
  - *Right:* the Glimmer graph. A finding node flips to `falsified`, invalidation propagates along `derived-from`/`cites` edges, and Gen-3 reads only the verified state.
  - Label the gate visually: claim → Stage-1 flag → Stage-2 asymmetric check → {supported, refuted, abstain}, with "refute only on clean execution".
- **Figure 2 (the money plot):** false-propagation rate (x) vs false-alarm rate (y) with every arm as a point and CI ellipses. This is the sensitivity/specificity frontier you keep invoking and never draw. It would also show honestly where 2-Stage sits relative to AgentRxiv.

## 6. The 3 Highest-Leverage Changes (2 Weeks)

Your cost per run is cents, so scale is not the constraint. Discipline is.

**1. Narrow the scope ruthlessly.**
- **New claim:** *In cumulative multi-agent science, verification must be asymmetric, execution-gated, and abstaining, and its verdicts must be persisted as state. Otherwise errors rebound or valid science is destroyed.*
- **Move to the appendix or cut:** Exp 5 (RNG), Exp 6 (width), the federation/prereg/firewall material, and most of Exp 4.
- **Retitle** around the phenomenon, e.g. *"Error Rebound and False-Alarm Collapse in Cumulative Agent Science"*, not around the tool.

**2. Rerun the core evidence properly, on fresh data, with the missing ablations.**
- **Freeze v2, then evaluate on untouched tasks.** Use the remaining DiscoveryBench real tasks plus `synth`. Pre-register the analysis (you built `glimmer prereg`, so use it).
- **Exp 3 sample size:** at least 30 Gen-1 seeds per arm and at least 3 independent runs, with bootstrap CIs on every number.
- **Arms:** Single-agent + asymmetric-verify prompt (no graph); AgentRxiv + prose retraction notes; gate without state; state without gate; full Glimmer.
- **Abstention reporting:** report the abstention/coverage rate and risk-coverage curves for the three-state result.
- **Robustness:** at least 2 executor model families, and a human-validated subset of around 100 HMS judgments with reported κ.

If typed graph state beats "AgentRxiv + retraction notes" on rebound, you have a real result. If it doesn't, you still have a clean, honest paper about gating and abstention.

**3. Give Exp 4 ground truth or demote it.**
- Build a labeled set: retracted or corrected papers from the Retraction Watch database, plus matched never-corrected controls from the same venues and years.
- Measure the true precision/recall of Tier-1 alone vs Tier-1+Tier-2.
- Remove the evaluation examples from the adjudicator prompt.

That converts "74% false alarms (by our own judge)" into a defensible measurement. If two weeks isn't enough, cut Exp 4 to one paragraph of qualitative case studies.

**Pivot alternative:** The contaminated-prior, multi-generation cascade setup may be the most reusable artifact here. A **Datasets & Benchmarks track** submission would ask much less of Glimmer's win margin and much more of the benchmark design, which is where the work is already strongest. It would include contamination protocols, rebound and false-alarm metrics, baselines, and multiple models.

---

*Note on the script at the end of your message:* I answered directly rather than running it. If you want a second independent sample via `claude -p --model opus`, I can run it, with two caveats:
- **Truncation:** `timeout=180` may cut off a long review.
- **Independence:** another Opus instance is not an independent reviewer of my judgment. A different model family would give you a more genuinely blind second read.

