# fuzzy-eval

A small harness for tracking how language models improve on hard-to-grade work: explaining complex solutions so humans can check them, calibrated judgment, hypothesis generation, research taste, reading organizations, multi-order reasoning, market judgment, and catching their own errors.

Public benchmarks reward what is easy to grade. This harness is built for a private test set drawn from your own work, graded blind and side by side, or against outcomes that resolve after the model answered.

## Why this exists

The capabilities that matter most in real knowledge work are the ones public benchmarks handle worst. A good explanation, a well-calibrated forecast or a sharp read of an organization has no single right answer to string-match against. So most evaluations either skip these skills or grade them with another model's opinion, and both choices hide the progress you care about.

fuzzy-eval takes the opposite approach. It accepts that these tasks are graded by a person or by the world, and puts its engineering effort into making that grading **fair, blind, reproducible and cheap enough to repeat every month**:

- **A person grades, blind.** Two models answer the same task. The grader sees the outputs as A and B in random order, picks one, and only then sees what a strong answer should have done.
- **The world grades, later.** Forecast tasks record a probability now and are scored when the question resolves, against the outcome and against a recorded consensus.
- **A model grades only with a key, and never itself.** Where an answer key exists, a judge model may grade against it, but it must be a different model from the ones being compared.

## What makes it different

Most eval harnesses optimize for scale: thousands of items, automated metrics, a leaderboard. This one optimizes for **trust in a small number**. With 24 tasks you cannot average away mistakes, so every source of leakage, drift or bias is closed off in code rather than by convention.

- **Frozen inputs, checked by hash.** Every input document is a snapshot with a SHA-256 in a manifest. The runner re-hashes the exact bytes it is about to send and refuses the task if they do not match. You cannot quietly "fix" an input between runs.
- **Frozen prompts.** Once a task version has produced a real output, its prompt is locked. Edit the prompt in place and `fe run` skips the task and names the run that froze it. A change means a new task version, and comparisons only happen within a version.
- **No memory, no hidden context.** Each request is built from three things only: a versioned system prompt (today it is one line stating the date), the task's input documents, and the task prompt. No history from other tasks, no user profile, no retrieval. `--dry-run` prints the exact request so you can see this.
- **Like-for-like model calls.** Models are called by exact API ID from a registry, never by an alias that can move. Reasoning effort is set explicitly and identically for every model. The ID the API returns is recorded, and a mismatch is counted.
- **Full traceability.** Every model call writes a record with the harness git SHA, prompt hash, inputs hash, a hash of the full request (the request itself is stored too), model IDs requested and returned, parameters, tool setting, token usage, cost and latency. A failed call writes a record with the error. There are no silent gaps.
- **Hard cost limits.** `fe cost estimate` prices a run before it happens, including a worst case where every call uses its full output budget and the cache never helps. A real run whose worst case is over the cap is refused before any model call. During a run, spending stops at the cap, and failed calls are counted at an estimate because they may still be billed.
- **Blind grading that stays blind.** The grading page is one self-contained HTML file with no network access (its content policy blocks requests). It contains no model names, and the A/B key lives in a separate file. The grading notes are held back until a choice is locked in, so they cannot steer the pick. Progress survives a reload, and grades are exported as JSON and re-ingested through the key.
- **Honest statistics for small samples.** Win rates come with Wilson intervals and a one-sided exact binomial test: 17 wins out of 24 counts as "B beats A", 16 does not. Brier scores are held back until 50 forecasts have resolved. Market tasks are scored against consensus and calibration, never against trading returns.
- **Private by construction.** The code is public and the test set is not, because a test set that ends up public ends up in training data. A privacy guard enforces that split (see below).

## How it is organized

- **This repo:** code, configuration, synthetic examples. Shareable.
- **Your data repo (private):** your tasks, input documents and results. Point the harness at it with `FUZZY_EVAL_DATA=/path/to/your-private-repo`. Keep it private.

```
fuzzy-eval/  (this repo)               your-data-repo/  (private)
  config/                                tasks/        task files, one per module
    models.yaml       model registry     inputs/       MANIFEST.yaml + frozen snapshots
    defaults.yaml     caps, effort       privacy/      denylist.txt
    system_prompts/   versioned prompts  results/      runs, grading pages, grades,
  src/fuzzy_eval/                                      reports, forecasts
  examples/           synthetic tasks
  tests/
```

All results are written under the data repo's `results/`. The runner refuses to write the output of a private task anywhere else, and `results/` is ignored in this repo as a backstop.

## Tasks and input files

A **task** is a YAML entry: an ID and version, the capability it tests, the date stated to the model (`as_of`), the tool setting, the input documents it uses, the exact prompt, and a grading spec. The grading spec names the method (side-by-side, answer-key judge, Brier, and others for later phases) and the grading notes: what a strong answer must say and must not claim, shown to the grader only after they choose.

An **input** is a document, transcript, thread or dataset. Each one has an entry in `inputs/MANIFEST.yaml` with its source, snapshot date, path and SHA-256. `fe snapshot add <input_id> <file>` copies the file in, records the hash and marks it ready. It never overwrites a different file and refuses new content for an input that is already ready. A task runs only when its status is `ready` and every input has a matching snapshot.

Inputs are sent in manifest order, each wrapped in a `<document id="..." title="...">` tag, followed by the task prompt. When the same documents are sent again to the same model (repeat samples), they are marked for prompt caching.

### The synthetic examples

`examples/` holds a complete, invented test set that the tests and CI run against. It is also the best way to see the format. It is built around a fictional bakery:

- `inputs/ex-bakery-memo.md`: a short delivery review recommending the bakery keep both delivery routes. It has one planted arithmetic error (the harbor route's driver cost is 18 × 24 = 432, not 342) and an overtime detail the table ignores.
- `inputs/ex-bakery-orders.md`: eight weeks of order counts per route, with a holiday week.
- `tasks/battery.yaml`: three tasks, one per grading style.
  - **EX1, explanation, side-by-side.** Explain to an owner with no accounting background whether the harbor route is worth keeping, in a way they could check. The notes reward catching the error, adding the overtime and naming what would change the conclusion.
  - **EX2, self-verification, answer key.** Find the arithmetic error and say whether the recommendation still holds.
  - **EX3, epistemics, forecast.** Give the probability that the north route tops 450 orders in a given week. Scored by Brier once it resolves.

## The offline test environment

Everything except a real run works without a network connection or an API key, so you can try the whole pipeline on the examples for free.

- **Mock client.** `fe run --mock` replaces the API with a deterministic fake. Its answer is derived from the request hash, so the same request always gets the same answer, and the answer never names a model. It reports token usage and can simulate failures. Mock runs are flagged and left out of reports, forecasts and default run selection, and they never freeze a prompt.
- **Sealed tests.** Every test runs with the data path and API keys removed from the environment, with git isolated from personal configuration, and with network connections refused at the socket level. A test that tried to call the API, or to read your private data, would fail. The suite (375 tests) runs on the synthetic examples only.
- **CI with no secrets.** GitHub Actions runs lint, format, tests and the privacy check, with no key and no data path.

**Planned, not built:** a simulated Slack workspace for the organizational-read capability. The model would follow a channel day by day while a hidden storyline plays out underneath, and be scored on when it connects the signals, whether its read is right, the quality of its interjections and its false alarms. The messages are to be written by a generator model that differs from the models under test. The scoring weights are in `SPEC.md` section 7; the module is phase 5.

## The privacy guard

`fe privacy-check` fails if any file in this repo, or its name, holds a path into your data repo, a task or input ID from it, or a term from your private denylist (client and company names, for example). Terms are matched as whole words in any case, and also inside identifiers, file names and slugs, so "Acme Corp" is caught in `acme-corp_notes.md` and `ACME_CORP_URL`. The data path is caught written in full, from the home directory, or as a relative `../` path.

`fe privacy-check --install-hook` installs three git hooks that look for anything from your private data repo. Two run when you commit: one checks the files you are about to commit and the other checks the commit message. The third runs when you push. It asks the remote what it already has, then checks every commit the push would add, so a commit made by `git cherry-pick`, `git revert`, `git rebase` or `git am`, or with `git commit --no-verify`, is checked before it leaves your machine. A push is stopped when the remote cannot be reached for that question. Run the install again after pulling a change to the hooks.

The hooks read `FUZZY_EVAL_DATA` from the environment git runs in. Where it is not set, as in some editors and git apps, they stop the commit or the push and say so: set the variable there, or use a terminal that has it. They also stop when git is started with `--git-dir` or `--work-tree` in a way that hides where the working tree is: run git from inside it. Three things are still yours to read: pull request titles and descriptions, anything you write on the hosting site, and whatever you push with `git push --no-verify` or with a git client that does not run hooks.

## Quick start

```
uv sync
export FUZZY_EVAL_API_KEY=...
export FUZZY_EVAL_DATA=~/code/my-eval-data
uv run fe privacy-check --install-hook
uv run fe validate
uv run fe cost estimate --suite battery --models haiku,opus
uv run fe run --suite battery --models haiku,opus
uv run fe grade build --run <run_id> --compare haiku opus
uv run fe grade ingest <downloaded-grades.json>
uv run fe score --run <run_id>
uv run fe report --month 2026-12
```

The harness reads both variables from the shell environment; it does not read a `.env` file. Without `FUZZY_EVAL_DATA` only `examples/` is available, and `--mock` needs no key.

Other commands: `fe snapshot add` freezes an input, `fe run --dry-run` prints the exact requests without sending them, and `fe forecast add | resolve | list --due` keeps the forecast record.

## Status

Phase 1 is built: config, privacy guard, schemas and validation, snapshots, the runner, the blind grading page, scoring, reports and the forecast record. The next step is the first real run: a Haiku-versus-Opus sanity check on 8 to 10 private tasks. If the eval cannot tell a small model from a frontier one, it is broken.

Later phases add an explanation round with planted errors and transfer questions, backtests against outcomes that came after the model's training data, monthly orchestration, the Slack scenario, correction replay, pushback, event backtests and adversarial reading. See `DESIGN.md` for the reasoning behind each capability and grading choice, `SPEC.md` for how the code works, and `PHASE1.md` for the build plan.
