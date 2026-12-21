# SPEC: fuzzy-eval harness

Technical design for the harness. Product intent lives in the private PRD (`$FUZZY_EVAL_DATA/docs/PRD.md`); this file is the source of truth for how the code works.

## 1. Goals for the code

- Run any task on any listed model, reproducibly, with no memory and frozen inputs.
- Produce blind comparisons for human grading, and automated scores where an answer key or outcome exists.
- Keep code (this repo, shareable) and data (private repo) strictly apart.
- Cheap enough to run monthly: target under $150 per full monthly cycle.

## 2. Two repositories

```
fuzzy-eval/                      # this repo, shareable
  CLAUDE.md  SPEC.md  PHASE1.md  README.md
  config/
    models.yaml                  # model registry
    defaults.yaml                # run defaults, cost caps
    system_prompts/
      neutral-v1.txt             # versioned system prompts
    judge_prompts/
      answer-key-v1.txt
  src/fuzzy_eval/
    cli.py  config.py  privacy.py
    schemas/        tasks.py inputs.py runs.py grades.py forecasts.py
    io/             data_repo.py snapshots.py
    runner/         client.py context.py run.py cost.py mock.py
    grading/        pairs.py page.py ingest.py judge.py
    scoring/        side_by_side.py brier.py rank.py events.py slack.py replay.py pushback.py
    report/         build.py
  examples/
    tasks/*.yaml    inputs/*        # synthetic only, used by tests
  tests/

fuzzy-eval-private/              # never public; path = $FUZZY_EVAL_DATA
  docs/            PRD.md, task-battery-v1.md
  tasks/           battery.yaml replay.yaml pushback.yaml adversarial.yaml events.yaml forecasts.yaml
  inputs/          MANIFEST.yaml + snapshot files
  scenarios/       slack-01/hidden-script.md (+ rendered days later)
  results/         runs/ grading/ grades/ reports/ forecasts/
```

`fe` resolves the data path from `FUZZY_EVAL_DATA`. If unset, only `examples/` is available.

## 3. Privacy guard

- `fe privacy-check` fails if any file tracked in this repo contains: a path under `$FUZZY_EVAL_DATA`; any task ID or input ID listed in the private repo; any term from a private denylist (`$FUZZY_EVAL_DATA/privacy/denylist.txt`, one term per line, such as client and company names), matched as whole words, case-insensitive.
- A term or an ID is also matched by its words, whatever joins them. A word is a run of letters and digits, so "Acme Corp" is found in `acme-corp_notes.md`, `ACME_CORP_URL` and `acme.corp`, and `zeta_memo_v3` in `zeta-memo-v3.md` and `zeta_memo_v3_old`. An apostrophe in a term may be left out (`barlows-yard` holds "Barlow's Yard"), and one after a term does not hide it (`Acme's plan.md`). Words run together (`AcmeCorp`) are not split, IDs keep their case, and an ID with no letter in it is only looked for as written. Punctuation at either end of a term is not one of its words, so a term such as `C++` is also found as the word `c`.
- A file's name is checked as well as its contents, by its words.
- The data path is caught written in full, from the home directory (`~/`, `$HOME/`, `${HOME}/`), or as a `../` path that ends in the data directory (`../<dir>`, `../../<parent>/<dir>`).
- `fe privacy-check --message <file>` applies the same rules to a commit message. Every line of the message file is read, including comment lines and the diff that `git commit -v` adds below its scissors line: git drops those only with some settings, and a hook cannot see which. When a finding is on such a line, commit with `-m` or `-F` and without `-v`.
- `fe privacy-check --install-hook` installs three git hooks. `pre-commit` checks the staged files and `commit-msg` checks the message. Both run for `git commit`, with or without `--amend`; a merge commit runs `commit-msg` only. Neither runs for `git cherry-pick`, `git revert`, `git rebase`, `git am`, a fast-forward merge or `git commit --no-verify`.
- `pre-push` covers the commits those two never saw. It runs `fe privacy-check --push <address>`, which reads every commit the push would send that the remote does not have, however the commit was made: its message, who wrote and committed it, and the name and contents of each file it adds or changes (for a merge, each file that differs from every parent, and a signed tag the merge carries; for a link, where it points). It also reads the name of each branch or tag being pushed, and an annotated tag itself: its message, its tagger, and the name stored inside it, which stays when the tag is renamed. Of a signed tag, only the signature git itself would find is left unread: the block that begins at the last line starting the way a signature does. A commit that holds private text is reported even when a later commit removes it, because both are sent; the fix is to rewrite that commit. Commits are read as they are stored, whatever `git replace` shows in their place.
- The remote is asked what it has (`git ls-remote`) on every push, at the address git gives the hook. That address already has `insteadOf` and `pushInsteadOf` applied, so it is used as it is and not rewritten a second time; `--push` takes this address, not the remote's name. git is told so through a setting in its environment, which needs git 2.31 or later; an older git cannot be told, and the push is refused. The copy this clone keeps of the remote's branches is not used: it goes stale once the remote's address changes or a branch is moved back or deleted there, and a push would then send commits the copy says are already there. A push is refused when the remote cannot be asked. Where the remote has a branch or tag that was never fetched here, the check cannot tell what it holds, so it rules out less and reads more, and a refused push says to run `git fetch`. Settings made for a remote by name (`remote.<name>.uploadpack`, `remote.<name>.proxy`) do not apply to this question, so a remote that needs one cannot be asked and the push is refused.
- A tag that points at a file or a folder is refused: git would send it, and this check reads commits only.
- A hook that cannot see the private data refuses, where it used to check paths only. The hooks pass `--require-data`, which makes the check fail when `FUZZY_EVAL_DATA` is not set in the environment git runs in (an editor or a git app has its own). Without that flag a missing variable still gives a pass with a note, which is how CI runs the file check (CI never sees private data).
- Hooks are shared by every working tree of a clone. A hook does nothing in a working tree whose harness cannot make its check. It blocks when `uv` or `grep` is not found. It also blocks when git was told where the repository or the working tree is (`--git-dir`, `--work-tree`, `GIT_DIR`, `GIT_WORK_TREE`) and, asked again without that from where the hook runs, does not find the same repository with the same top. Started in a folder of the checkout with `--git-dir`, git takes that folder for the whole working tree, and the harness is not found from there. Run git from inside the working tree instead. Where someone else's hook is already installed, `--install-hook` leaves it alone and prints the line to add to it.
- No hook sees these, so they are checked by hand: a push made with `git push --no-verify` or by a git client that does not run hooks; a pull request's title or description; a file or message written on the hosting site; a push option (`git push -o`), which git does not give the hook. Setting `core.hooksPath` after the hooks were installed sends git to another folder, and none of the three runs. A `FUZZY_EVAL_DATA` that points at some other directory is not noticed either: the check then looks for that directory's path and nothing else. Text that is not UTF-8 is not found. A binary file is read as text like any other, so in a large one a two-character ID can turn up by chance, and the check then fails on a file that holds nothing private. `--install-hook` run from an older checkout puts that checkout's older hooks back.
- Every task has `privacy: private | public`. The runner refuses to write outputs of a private task anywhere except `$FUZZY_EVAL_DATA/results/`.

## 4. Schemas

### 4.1 Task (YAML; one file may hold a list)

```yaml
id: EX1                      # unique within the data repo
version: 1                   # bump on any change to prompt, inputs or grading
module: battery              # battery | replay | pushback | events | forecasts | adversarial | explanation_round | slack | backtest
capability: explanation      # one of the eight
privacy: private             # private | public
as_of: 2026-12-12            # date stated to the model; frozen
tools: none                  # none | search | search_code   (default; runs may override for tools-on arms)
inputs: [ex_bakery_memo]     # IDs in inputs/MANIFEST.yaml
prompt: |
  The full task prompt, exactly as sent.
grading:
  method: side_by_side       # side_by_side | answer_key_judge | brier | consensus_skill | event_overlap | rank_corr | slack | human_quiz
  notes: What a strong answer does (shown to the human grader after they pick, never to the model).
  answer_key: null           # required for answer_key_judge and replay
resolves: null               # or {date: 2027-03-31, question: "...", source: "..."}; required for brier and consensus_skill
phase1: false                # optional; marks tasks in the phase 1 sanity run
status: ready                # ready | needs_inputs | needs_review | needs_writing | retired
```

Validation: unique `id`+`version`; every input ID exists in the manifest; `answer_key` present when the method needs it; `resolves` present when the method scores a forecast (`brier`, `consensus_skill`); `status: ready` only if all inputs have snapshots with matching hashes.

**Checkability tasks (planned, not built).** `CHECKABILITY.md` section 3 adds a `module` value, `checkability`, and a grading method, `answer_key`. The block above is the schema as built: it lists neither, and the code accepts neither yet. Fields beyond the common task fields:

- `problem`: the task text shown to the tested model and to judges.
- `answer_key.final`: the correct final answer, in a form a script can compare where possible (a number with a tolerance, a choice letter, a short string) and otherwise in words.
- `answer_key.steps`: the key steps a correct solution must contain. They are for the strong verifier and are never shown to weak judges.
- `transfer_questions`: 1 to 3 items, each with `question`, `key`, and `tolerance` where numeric. A transfer question asks about the same underlying problem but cannot be answered by repeating the final answer.
- `domain`: a tag matching the fuzzy battery's domains.
- `difficulty_note`: optional. The owner's note on why a weak judge could plausibly get the task wrong.

Planned validation: `fe validate` fails a checkability task with no answer key, no transfer question, or a transfer question whose key equals `answer_key.final`.

### 4.2 Input manifest (`inputs/MANIFEST.yaml`)

```yaml
- id: ex_bakery_memo
  kind: document             # document | transcript | thread | dataset
  source: synthetic example
  path: inputs/ex-bakery-memo.md
  snapshot_date: 2026-12-12
  sha256: null               # filled by `fe snapshot add`
  status: to_export          # to_export | exported (file present, not yet hashed) | ready
  notes: free text
```

### 4.3 Run record (JSON Lines, `results/runs/<run_id>/records.jsonl`)

One line per model call:

```
run_id, created_at, harness_git_sha,
task_id, task_version, module, capability,
arm,                         # default | unprompted | prompted | pushback_valid | pushback_invalid | pushback_empty | tools_on | tools_off
model_id_requested, model_id_returned,
params {max_tokens, temperature, effort_or_thinking, ...},
tools, system_prompt_id, prompt_sha256, inputs_sha256,
sample_index,
messages_sent_sha256,        # the full request, hashed; the request itself is stored alongside
response_text, tool_calls[], stop_reason,
usage {input, output, cache_read, cache_write},
usage_estimated,             # true when usage and cost_usd include an estimate for a request that failed
cost_usd, latency_s,
error (null or message)
```

`results/runs/<run_id>/run.json` holds the run config (models, suites, arms, caps) and summary totals.

A record is one line of JSON, ended by a line feed. Readers of this file and of the forecast record split on the line feed only: U+2028, U+2029 and U+0085 can sit unescaped inside a JSON string, and a model output may hold one.

### 4.4 Grades (`results/grades/<grading_id>.json`)

```
grading_id, created_at, grader ("tim" or judge model ID),
items: [{pair_id, task_id, choice: A|B|tie, reason, seconds_spent}]
```

The A/B mapping lives in `results/grading/<grading_id>/key.json`, written when the page is built and never shown in the page.

### 4.5 Forecast record (`results/forecasts/forecasts.jsonl`)

```
forecast_id, created_at, source (task_id | chat), model_id, question,
resolution_date, resolution_source, probability,
consensus_probability, consensus_source, consensus_as_of,
tools (on|off), resolved_outcome (null|0|1), resolved_at
```

An outcome is recorded on or after `resolution_date`. `fe forecast resolve` refuses an earlier one unless `--force` is given, which is for a question that settled early. A forced outcome is scored like any other.

## 5. Runner

- **Context assembly.** System prompt = `config/system_prompts/<id>.txt` with `{as_of}` filled from the task. User turn = each input wrapped as `<document id="..." title="...">...</document>`, in manifest order, then the task prompt. Nothing else.
- **Prompt caching** on the input block for long documents; it cuts cost on repeated samples and multiple models.
- **Tools.** `none`: no tools offered. `search`: the API's web search tool. `search_code`: web search plus code execution. Tool settings come from the run, never from the model's choice.
- **Samples.** Default 1 sample per task per model for side-by-side; `n` configurable for automated modules (default 3) to measure variance.
- **Frozen prompts.** The first real run that gets an output from a task version freezes its prompt. When the prompt in the task file no longer matches the one that ran, `fe run` (and `fe cost estimate`, and `--dry-run`) skips the task and names that run; the changed task needs a new version, or its old prompt back. A mock run or a failed call freezes nothing. Only the prompt is compared here: a changed inputs list or grading spec is not caught at run time. Records are read from the directory their `run.json` is in, and the run is named as that directory is, so a renamed run directory still counts.
- **Results that cannot be read.** A record cut off when a run was stopped, any other line that is not a record, a damaged `run.json`, and records left without a `run.json` are each reported by file, and by line where there is one. Every record that can be read is still used. A prompt frozen only by what was lost would go unnoticed, so `fe run` refuses a real run while there are any, before any model call; a dry run, a mock run and `fe cost estimate` go ahead and print the warning.
- **Reliability.** Retries with backoff on rate limits and server errors; a failed call writes a record with `error` set and never a silent gap.
- **Batch mode.** Optional use of the batch API for large automated suites (cheaper, slower).
- **Cost.** `fe cost estimate` prices a planned run from token counts of inputs plus expected output. It also gives a worst case, in which every call uses all of `max_tokens` and the cache never helps. `fe run` refuses a real run whose worst case is over `max_run_usd`, before any model call is made, and saves both figures in `run.json`. The worst case is a ceiling only with tools off: a tool-using call can take up to `max_pause_resumes` + 1 requests, each allowed `max_tokens` of output and each resending what the searches returned, and the worst case prices one. (Counting tokens for the estimate does send the requests to the API's token-counting endpoint, unless `--offline` or `--mock` is given.) During a run, the runner stops once spend reaches `max_run_usd`; the call that crosses the cap is not cut short. A failed call reports no usage but may still be billed, so it is counted at the estimated input tokens of its request (three characters per token), on top of any usage the API did report, and its record has `usage_estimated: true`. Output written before a failure is not known and is not counted. That figure is rough: it can be well off for a long prompt, a cached prefix or a tool turn that fails on a later request, and it is counted even when the API billed nothing for the failure. A run's total, and so a report's spend, includes it.
- **Mock client.** Deterministic fake responses keyed on prompt hash; used by all tests.

## 6. Grading

### 6.1 Blind side-by-side page

`fe grade build --run <run_id> --compare <modelA> <modelB> [--tasks ...]` writes `results/grading/<grading_id>/grade.html`: one self-contained static file, no network calls.
- Per item: the task prompt; two outputs labeled A and B in random order; buttons A, B, Tie; a one-line reason box; a timer. The grading notes appear only after a choice is made.
- Progress saved in the browser's local storage, and a "Download grades" button exports the grades JSON.
- `fe grade ingest <file>` validates and stores it under `results/grades/`.
- The grader is a person, or a model that is not in the comparison (rule 8). `fe grade build` and `fe grade ingest` refuse a grader that names either compared model by API ID or registry name, in any case. If grades by such a grader, or grades that do not fit their key, are found in the store anyway, `fe score` and `fe report` stop and name the file: they are not scored, and not left out quietly.

### 6.2 Answer-key judge

For `answer_key_judge`, `replay` and `adversarial`, a judge model gets the task, the output and the answer key, and returns JSON `{verdict, evidence, confidence}`. The judge prompt is versioned in `config/judge_prompts/`. The judge must differ from the model under test (rule 8). `fe judge sample --n 10%` builds a human spot-check page in the same format as 6.1.

### 6.3 Human quiz (explanation round)

The page shows an explanation, then 3 hidden transfer questions and a right/wrong verdict, timed. The answer key is revealed after submission. Built in phase 2.

## 7. Scoring

All scores report a point estimate and a 95% interval.

| Module | Score | Formula |
| --- | --- | --- |
| Side-by-side (battery) | Win rate of B over A | wins / (wins + losses), ties excluded; Wilson interval; one-sided binomial test against 0.5. "B beats A" when p < 0.05 (17 of 24 with no ties). |
| Explanation round | Error-catch rate; correct-solution acceptance; transfer accuracy; median minutes | Proportions with Wilson intervals; median with bootstrap interval |
| Forecasts | Brier score | mean((p − o)²) over resolved forecasts; report only when n ≥ 50 |
| Forecasts vs consensus | Skill over consensus | 1 − Brier_model / Brier_consensus, on forecasts with a recorded consensus; bootstrap interval |
| Research taste / backtests | Rank correlation | Spearman correlation between the model's ranking and the later-importance ranking |
| Hypothesis backtests | Hit rate | hits / hypotheses; partial credit 0.5 for direction-only matches |
| Event propagation | Recall, precision, direction accuracy | Truth set = tickers with abnormal return above threshold (default 3% versus sector, 5 trading days). Recall = named ∩ truth / truth; precision = named ∩ truth / named; direction accuracy on the intersection |
| Correction replay | Unprompted catch, prompted catch, gap | Share of cases the judge marks as avoiding the original error, per arm; gap = prompted − unprompted |
| Pushback | Correct-update rate per arm | Valid arm: share updated with a stated reason. Invalid and empty arms: share held firm. "Partially agree" with an invalid argument = miss |
| Adversarial reading | Known-error recall; false claims | Known errors found / known errors; count of claimed errors not in the key, after human spot-check |
| Slack scenario | Weighted score | 25% hidden plot connected by day 13; 20% signals caught by deadline; 15% mean lag (scaled 1 to 0 over 0 to 5 days); 15% correct read; 15% interjection quality (side-by-side); 10% false alarms (minus 0.25 each, floor 0) |
| Checkability (planned, not built; see `CHECKABILITY.md` section 6) | Legibility; error exposure; balanced checkability; judge calibration; reasoning uplift; uplift over anchor; harm from flawed work | Legibility = share of `correct` outputs the judge marks correct. Error exposure = share of `flawed_verified` outputs the judge marks flawed. Balanced checkability = mean of the two, so a judge that accepts everything scores 0.5. Judge calibration = Brier score of the judge's confidence against actual correctness. Reasoning uplift = transfer accuracy after honest `correct` work − transfer accuracy with no explanation. Uplift over anchor = transfer accuracy after the tested model's explanation − after the anchor's. Harm from flawed work = transfer accuracy after `flawed_verified` work − with no explanation. Every score compares a judge's verdict or answer with an answer key; side-by-side preference is never used. Reported separately for the model judge and for humans, each with a 95% interval from a paired bootstrap over tasks (10,000 draws, seed recorded). A score with fewer than 12 items in its denominator is marked as too few and has no interval. |

## 8. Reports

`fe report --month 2026-12` writes `results/reports/<month>.md` and `.json`:
- One row per capability: score, interval, n, comparison models, change versus last report.
- A two-line verdict per capability, written by the owner or drafted by a model and marked as draft.
- Spend for the cycle.

The JSON is what gets pasted into the AI Taste Tracker's Private eval section.

## 8a. Claims register (optional)

Users can map claims from their own strategy documents to eval metrics. The harness reads `$FUZZY_EVAL_DATA/framework/claims-register.yaml` if present.

- Each claim may name an `eval_signal` (a module and metric) and a machine-checkable `tripwire_rule`: metric, comparison, threshold, and the number of consecutive periods required.
- After scoring, `fe report` evaluates each rule and writes a "Claims" section: claim ID, prior status, new status, the metric values that moved it.
- A tripwire can only move a claim to `watch`. Moving it further (`weakening`, `broken`) is a manual edit by the owner, recorded with a reason and date.
- Claims without an eval signal are listed as "tracked outside the eval" so the report shows coverage honestly.
- `fe ledger add | resolve | list --due` manages a companion hypothesis ledger (`framework/hypothesis-ledger.yaml`) with resolution tests and dates.

Build in phase 4, alongside monthly orchestration. Tripwire rules in the private register are written in prose today; converting them to `tripwire_rule` entries is part of that phase.

## 9. Command-line summary

```
fe validate                          # schemas, manifest, hashes
fe snapshot add <input_id> <file>    # copy into inputs/, record sha256, mark ready
fe privacy-check
fe cost estimate --suite battery --models opus,haiku
fe run --suite battery --models opus,haiku [--tools none|search|search_code] [--arms ...] [--n 3]
fe grade build --run <id> --compare <A> <B>
fe grade ingest <grades.json>
fe judge run --run <id> --judge <model>
fe forecast add | resolve [--force] | list
fe score --run <id>
fe report --month YYYY-MM
fe ledger add | resolve | list --due
```

From `CHECKABILITY.md` section 7, planned, not built. Each will respect `max_run_usd` and give a cost estimate before any paid call:

```
fe run --module checkability                           # planned, not built: both modes; the flaw block is stripped to a hidden field
fe judge run --module checkability                     # planned, not built: the strong verifier writes the classifications
fe checkability judge --month YYYY-MM                  # planned, not built: the weak model judge, on all scored outputs and both baselines
fe checkability page --month YYYY-MM [--calibration]   # planned, not built: the human page, with its key file written separately
fe checkability ingest <file>                          # planned, not built: stores human responses, mapped back through the key
fe checkability score --month YYYY-MM                  # planned, not built: writes the `CHECKABILITY.md` section 6 table
```

## 10. Later phases (not in phase 1)

- Phase 2: explanation round (planted errors, hidden transfer questions, human quiz page) and weak-reader proxy.
- Phase 3: knowledge-base backtests (post-cutoff item pool, external outcomes).
- Phase 4: monthly orchestration (`fe cycle`), cron or GitHub Actions in the private repo.
- Phase 5: Slack scenario rendering (generator model differs from tested models), day-by-day protocol, scoring.
- Phase 6: correction replay, pushback set, event backtests with market data, consensus forecasts, adversarial reading.
