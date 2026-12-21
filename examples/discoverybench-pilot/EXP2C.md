# Exp 2C: why Glimmer trailed the baseline, and what fixing it did

**Result:** the fixes moved Glimmer from last to first on fresh tasks, but no lead over a real baseline is statistically established.

## Fresh tasks (n = 89, 59 distinct answers, 49 false claims)

The method, metric and analysis were committed (`1010827`) before these tasks were run. Balanced accuracy counts "inconclusive" as wrong.

| Arm | Caught false | Kept true | Balanced accuracy (95% CI) | Glimmer minus this arm (95% CI) |
|---|---|---|---|---|
| **Glimmer, fixed** | 41/49 | 26/40 | **74.3** (62.3 to 84.4) | |
| Glimmer evidence, old rule | 43/49 | 22/40 | 71.4 (59.5 to 81.1) | +3.0 (-3.6 to 9.5) |
| Prose archive, same fixes | 35/49 | 28/40 | 70.7 (59.0 to 80.6) | +3.6 (-1.8 to 9.5) |
| Prose archive, original (primary) | 33/49 | 29/40 | 69.9 (58.5 to 80.4) | +4.4 (-8.1 to 17.0) |
| Glimmer v2, as published | 37/49 | 24/40 | 67.8 (55.4 to 79.8) | +6.6 (-9.2 to 21.3) |

When all of Glimmer's analyses agreed (71 of 89 tasks) it was right 57 times (80%); otherwise 10 of 18.

**The frozen no-data control is not usable.** Its prompt sat under an "Executed evidence" heading, so it abstained on 78 of 89 tasks.
Rerun afterwards with the development wording it scored 38.3 (`no_data_posthoc.json`). That rerun is post hoc.

## What was wrong (from the 72 Exp 2B tasks, now development data)

1. **Agents wrote code without seeing data values.** Showing them raised tasks with two clean labs from 36/72 to 71/72, but the baseline's balanced accuracy only from 58.1 to 59.8. Crashes were not the main problem.
2. **Conclusions were written before the results existed.** One script printed "positively and significantly impacts" under a coefficient of -40.8 (p = 0.54). Scripts now print numbers only.
3. **The adjudicator called claims false when only the figure differed.** Interviews ranked first, as published, at 50.0% instead of 69.4%, and all three votes were "refuted". A refutation now needs evidence for a rival conclusion. On identical development evidence this moved balanced accuracy from 61.7 to 69.3; on fresh tasks the gain was +3.0 and not significant.

## What limits the score now

Many remaining errors are cases where the supplied data do not show the published answer:

- "Females had lower average wealth in 1985": the data give females about $2,181 more (p = 0.23).
- "Incarceration costs high-income Black individuals less": three analyses found a larger loss.
- Several archaeology answers depend on the sign of a principal component, which is arbitrary.
- World Bank answers say education spending raises income; the supplied series correlate negatively. These true claims scored 0/5 in development.

The labels mean "matches the paper", not "supported by these data". A verifier that follows the data is penalised for it.

## Next

1. **Test what Glimmer is for.** Here every claim arrives as bare prose, so verifiers guess the paper's filters. Attach a run-record (code, filters, data hash) to each claim and compare with prose plus the same facts as text.
2. **Use labels computed from the data**, for example claims generated from executed reference analyses.
3. **Use enough independent answers.** Going by the interval above, showing a 3.6-point lead over the equally equipped archive needs roughly 2.5 times as many.

## Other caveats

- One executor model (`gemini-3-flash-preview`), one run per task.
- Exp 2B's judge was told whether each claim was true and what verdict the system gave, so it was not blind. Exp 2C compares verdicts with labels directly.
- The fresh tasks reuse the development datasets, with different questions and answers. Economics and biology have none left.
