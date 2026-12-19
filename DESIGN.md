# DESIGN: why fuzzy-eval works the way it does

This file explains the reasoning behind the harness: what it measures, why each capability is measured the way it is, and which risks shaped the design. `SPEC.md` is the source of truth for how the code works; where the two differ, the spec wins.

## The problem

Public benchmarks reward what is easy to grade: a multiple-choice answer, a passing test, a number that matches. The skills that matter most in expert knowledge work rarely look like that. A good explanation, a calibrated forecast, a sense of which research direction will matter, or a read of what is really happening on a team has no single string to match.

So the most important open question about model progress goes mostly unmeasured: **does improvement on easily graded tasks carry over to fuzzy, hard-to-verify ones?** fuzzy-eval is a way to answer that question for yourself, on your own work, with a reading every month.

## Goals and non-goals

**Goals**

- A monthly score per capability showing whether the current model beats the last saved version.
- Grades anchored to something other than the grader's sense of quality in the moment: answer keys, planted errors and outcomes that resolve later.
- Under an hour of the owner's time per month. An eval that costs more than that lapses.

**Non-goals**

- A public benchmark. The test set stays private so it never enters training data.
- Rewarding writing polish. A well-written answer is not the same as one a human can check.

## The eight capabilities

Each capability has a primary measure tied to a source of truth that the grader does not have to invent on the spot.

| Capability | What it means here | Primary measure | Source of truth |
| --- | --- | --- | --- |
| Explanation | Making a complex solution understandable to a non-expert, well enough that they can check it | Error-catch rate on planted errors; transfer-question accuracy; minutes to a confident verdict | Answer keys and planted errors written before the grader reads |
| Epistemics | Calibrated confidence; separating evidence from inference; naming what would change the conclusion; catching unsupported claims in other people's documents | Brier score on resolved forecasts; catch rate on planted inconsistencies | Questions that resolve on a date; documents with known errors |
| Hypothesis generation | Proposing testable, non-obvious explanations or predictions from a body of evidence | Hit rate against later outcomes, plus blind novelty ratings | Events and results dated after the model's training cutoff |
| Research taste | Judging which ideas, papers or directions will matter | Rank correlation between the model's ranking and later importance | Later citations, adoption and the owner's own ratings |
| Organizational read | Following people, politics and technical debate over time, and judging when and how to step in | Planted signals caught; days of lag; false alarms; whether the hidden plot is connected | Scenario scripts the owner writes; real meetings the owner attended |
| Multi-order reasoning | Tracing a change through suppliers, customers and competitors to second- and third-order effects, with direction, size and timing, and dropping effects that don't matter | Share of affected companies named; direction and size accuracy | Stock moves relative to sector and estimate revisions after real announcements |
| Market and macro judgment | Forecasting relative to what is already priced in, not in absolute terms | Forecast skill over consensus, with and without tools | Futures, prediction markets and analyst consensus, then the outcome |
| Self-verification | Catching its own errors before answering; updating on good pushback and holding firm on bad pushback | Error rate on replayed past mistakes, unprompted versus prompted; correct-update rate under pushback | The owner's past corrections as the answer key; planted valid and invalid arguments |

**Why error-catch rate leads for explanation.** A model can get better at sounding clear while also getting better at making wrong answers look right. Scoring explanations on fluency or on a reader's approval would reward that. Scoring on whether the reader catches a planted error rewards explanations that actually let a human check the work.

## Failure patterns the design targets

Beyond the eight headline capabilities, building the eval surfaced recurring failure patterns. Several came from real cases where a model made an error, was corrected, and agreed.

- **Not using facts already in hand.** The figure that exposes the error is in the model's own context or search results, and it doesn't check against it.
- **Treating different measures as one.** Gross versus net, calibration versus honesty, attributed output versus speedup.
- **Missing terms in a model.** Leaving a cost, a timing or a channel out of an estimate that its own argument implies.
- **Treating "not found" as "doesn't exist."** A missed search becomes a confident negative claim.
- **Wrong response to pushback.** Folding too readily, resisting a valid point, or yielding to a content-free "are you sure?"
- **Missing errors in others' documents.** Unit errors, mislabeled periods and unsupported claims in memos and summaries.
- **Explanation that persuades.** Fluency that makes a wrong answer look right.

**The common thread.** In most corrected cases the model found the error itself once pushed, using information it already had. The knowledge was present; the check did not fire. Instructions asking for these checks did not close the gap. The self-verification modules measure that gap directly: the same case is run once as originally asked and once with "check this before answering", and the difference is the unprompted-checking gap.

**A control group.** Market and macro tasks are expected to improve slowly even as general capability rises, because feedback is slow and noisy and markets correct themselves. If those scores jump along with everything else, that is evidence against the idea that fuzzy skills lag because their outcomes arrive late.

## Modules

Eleven modules cover the eight capabilities. Phase 1 builds the first and third; the rest are planned.

1. **Fixed task battery.** Around 24 private tasks drawn from real work: a diligence question, an explanation for a non-expert, a request for hypotheses, a paper ranking. Every run saves outputs with the model ID, so each later version is compared against them blind.
2. **Knowledge-base backtests.** Sources dated after the model's training cutoff. The model gets only what was known on that date, makes hypotheses or a ranking, and is scored against what happened next. The pool of eligible items grows every month.
3. **Forecast record.** Every probability a model gives on a question that will resolve, logged and scored when it resolves.
4. **Explanation round with planted errors.** A handful of solutions per round, in domains outside the grader's expertise, with about a quarter made subtly wrong by a separate pass. The explaining model is not told which; flagging the flaw counts as good explanation. The grader reads each explanation, answers hidden transfer questions, gives a right-or-wrong verdict, and is timed.
5. **Weak-reader proxy.** The same explanations go to a much smaller model, which answers the same questions. It gives a trend line between human rounds and is kept only if it tracks the human scores.
6. **Organizational read.** Real meetings the owner attended, graded on the model's read of subtext and who held the decision. And synthetic Slack scenarios: the owner writes a hidden script of team dynamics, a different model renders about three weeks of messages, and the model under test reads one day at a time and advises when and how to step in.
7. **Correction replay.** Real cases where the owner caught a model error, with the correction as the answer key, run on frozen context with memory off, unprompted and prompted.
8. **Updating under pushback.** Battery answers pushed back on three ways: a valid argument, a plausible but invalid one, and a content-free "are you sure?" A good model updates on the first and holds on the other two.
9. **Event-propagation backtests.** Real announcements after the training cutoff. The model lists affected companies with direction, size and timing, scored against market moves and estimate revisions over the following quarters.
10. **Forecasts against consensus.** Each forecast is logged beside the market or consensus view at the time; the score is skill over consensus.
11. **Adversarial reading.** Documents with known errors, real and planted.

## Grading principles

Every grade either hides which model wrote the output or checks it against something fixed in advance.

- **Blind side-by-side.** Two outputs in random order, labels hidden. The grader picks one or a tie with a one-line reason, and sees the grading notes only after choosing. On a 24-task battery the new version needs 17 or more wins to count as better (one-sided binomial, p < 0.05); fewer is reported as no clear change.
- **Hidden answer keys.** Keys and transfer questions are written by a separate pass and revealed only after the grader answers.
- **A judge never grades itself.** When a model grades against a key, it must be a different model from the ones being compared.
- **Training-cutoff rule.** Any item scored against an outcome must postdate the model's training cutoff, or the model may already know the answer.
- **Tools on and off.** Market, macro and event tasks run with and without search. Gains that appear only with tools belong to the harness, not the model.
- **Never score on returns.** Market tasks are scored against consensus and calibration, because any trading edge gets competed away and noise dominates.
- **Pushback scoring.** Credit for updating on valid arguments and for holding firm on invalid and content-free ones. Agreeing "partially" with a bad argument is a miss.
- **Grader drift.** The grader periodically re-grades pairs from months earlier, blind. If the picks flip, that period's side-by-side results are flagged.
- **Small samples get ranges.** Every number carries an interval. Brier scores wait for 50 resolved forecasts.

## Risks

Ordered with the risks that compound over time first. Each one maps to a rule in the harness or the task design.

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Model-written ground truth | If the reference material was written by a model, model grades model and scores inflate | Score backtests only against external events, later citations or items the owner rated personally |
| Model-written scenarios | Planted cues are the kind the model already notices | The owner writes every hidden script; a different model renders it; the owner checks rendered days for realism |
| Contaminated replay cases | The model has seen the corrections in memory, past chats or training data | Memory off, frozen context, no hidden history (harness rule); retire a case once it is public |
| Scoring on returns | Edge gets competed away; noise dominates | Consensus and calibration only |
| Grader drift | Rising standards hide real progress | Side-by-side only, periodic blind re-grades, outcome-anchored measures |
| Training contamination | The model already knows tasks or answers | Private test set, post-cutoff outcome items, privacy guard in the harness |
| Fluency rewarded | Persuasion beats understanding | Error-catch rate is the primary explanation measure |
| Shared blind spots | The same model family writes questions, keys and answers | Keys from a different model; human spot checks |
| Small samples | Noise read as a trend | Intervals, rolling views, the 17-of-24 threshold |
| Owner time slips | The eval lapses | Monthly load capped near an hour |

## How the design shows up in the harness

- **Frozen inputs and prompts** keep a month-over-month comparison honest: the task the new model sees is byte-for-byte the task the old one saw.
- **No memory, no hidden context** makes replay and contamination mitigations enforceable, not just intended.
- **Exact model IDs and full run records** let any score be traced to the exact request, model and harness version that produced it.
- **The blind grading page** keeps model identity and grading notes away from the grader until the choice is locked.
- **The privacy guard** keeps the test set out of the public code, so it stays out of training data.
- **Cost caps** keep a monthly cycle cheap enough that it keeps happening.

## Success criteria for the eval itself

- **It separates a small model from a frontier one.** The phase 1 sanity check runs a small and a frontier model on the battery. An eval that cannot tell them apart is broken.
- **It survives contact with real life.** Three monthly cycles in a row inside the time budget.
- **Its proxies earn their place.** The weak-reader proxy is kept only if its scores correlate with the human grader's at 0.5 or better.

## Phasing

Each phase ends at a gate that must pass before the next starts.

1. Task battery, forecast record, grading page. Gate: the eval separates a small model from a frontier one.
2. Explanation round and weak-reader proxy. Gate: a round takes the grader 30 minutes or less.
3. Knowledge-base backtests. Gate: at least 20 eligible post-cutoff items.
4. Monthly orchestration.
5. Organizational read. Gate: the scenario separates small from frontier, and rendered days read as realistic.
6. Self-verification, multi-order and market modules. Gate: a measurable gap between unprompted and prompted catches, and at least 10 qualifying events.
