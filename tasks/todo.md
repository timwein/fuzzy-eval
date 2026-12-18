# Phase 1, steps 1 to 8: plan and verification rubric

The plan is `PHASE1.md`. This file tracks progress and holds the rubric each step is graded against.
Every rubric line names the test (or manual check) that proves it. Nothing here refers to private data.

## Progress

- [x] Step 1: scaffold
- [x] Step 2: config, data path, privacy guard
- [x] Step 3: schemas and validation
- [x] Step 4: snapshots
- [x] Step 5: runner
- [x] Step 6: blind grading page
- [x] Step 7: scoring and report
- [x] Step 8: forecast record
- [ ] Stop before step 9 with a cost estimate

## Rubric

### Step 1: scaffold

- [ ] 1.1 `uv run fe --help` exits 0 and lists the commands
- [ ] 1.2 `uv run ruff check .` and `uv run ruff format --check .` are clean
- [ ] 1.3 `uv run pytest` passes with no network and no `FUZZY_EVAL_DATA`
- [ ] 1.4 `.gitignore` covers `results/`, `.env` and any path containing `fuzzy-eval-private`
- [ ] 1.5 CI runs lint, tests and the privacy check with no secrets and no data path

### Step 2: config, data path, privacy guard

- [ ] 2.1 `config/models.yaml` holds exact IDs for the current Haiku, Sonnet, Opus and Fable models, confirmed against the API model list, with prices from the pricing page
- [ ] 2.2 `config/defaults.yaml` holds `max_tokens`, default samples and `max_run_usd: 25`
- [ ] 2.3 Data path: unset means examples only; a missing directory is a clear error; a path inside this repo is a clear error
- [ ] 2.4 Privacy check fails on a denylisted term (whole word, any case) and ignores the term inside a longer word
- [ ] 2.5 Privacy check fails on a file that contains a path under the data directory
- [ ] 2.6 Privacy check fails on a private task ID or input ID
- [ ] 2.7 Privacy check passes on a clean repo, and with no data path at all (the CI case)
- [ ] 2.8 `--staged` reads the index, so a staged term fails even when the working copy is clean
- [ ] 2.9 A tracked file under `results/` or named `.env` fails with no private data needed
- [ ] 2.10 The pre-commit hook installs, blocks a bad commit, and does nothing in a checkout without the harness
- [ ] 2.11 The API key comes only from `FUZZY_EVAL_API_KEY`; a missing key is a clear error; no `.env` is read or written

### Step 3: schemas and validation

- [ ] 3.1 A duplicate ID and version is caught; the same ID with a new version is allowed
- [ ] 3.2 An input missing from the manifest is caught
- [ ] 3.3 A hash mismatch is caught
- [ ] 3.4 A missing answer key is caught
- [ ] 3.5 A `ready` task whose input has no snapshot is caught
- [ ] 3.6 An unknown field or a bad enum value is caught, and the message names the file and task
- [ ] 3.7 Draft-shaped files are listed as "not validated: module not built yet" and do not fail
- [ ] 3.8 `fe validate` prints tasks by status, exits 1 on any issue and 0 otherwise
- [ ] 3.9 The three example tasks (side-by-side, answer-key, forecast) validate, and their input hashes match

### Step 4: snapshots

- [ ] 4.1 `fe snapshot add` copies the file, records the SHA-256, sets `status: ready` and `snapshot_date`
- [ ] 4.2 Comments and layout in the manifest survive the rewrite
- [ ] 4.3 After one byte changes, the runner refuses the dependent task and validation reports the mismatch
- [ ] 4.4 Adding the same content again changes nothing; different content for a ready input is refused
- [ ] 4.5 An unknown input ID is a clear error
- [ ] 4.6 Tasks whose inputs are not all ready are skipped with a list that names the missing inputs

### Step 5: runner

- [ ] 5.1 The request holds the system prompt (with `as_of`), the documents in manifest order, and the task prompt, and nothing else
- [ ] 5.2 `--dry-run` prints the exact request, sends nothing and writes nothing
- [ ] 5.3 Each record has every field in SPEC 4.3; `run.json` has the config and totals
- [ ] 5.4 The example suite runs offline on two mock models
- [ ] 5.5 A failed call writes a record with `error` set and the run continues
- [ ] 5.6 The run stops at the cost cap and `run.json` lists the calls that did not run
- [ ] 5.7 Cost: per-model prices, cache reads and writes, and the long-prompt price tier
- [ ] 5.8 Samples default by grading method; `--n` overrides
- [ ] 5.9 The tool setting comes from the run when given, otherwise from the task
- [ ] 5.10 The cache marker is added only when a prefix repeats in the plan
- [ ] 5.11 Outputs of a private task are refused anywhere but the data repo's `results/`
- [ ] 5.12 The stored request hashes to `messages_sent_sha256`
- [ ] 5.13 Models resolve to exact IDs from the registry; an unknown name is an error; the returned ID is recorded
- [ ] 5.14 `fe cost estimate` prices a planned run; a real run whose estimate exceeds the cap is refused
- [ ] 5.15 The mock client is deterministic and keyed on the request hash

### Step 6: blind grading page

- [ ] 6.1 The page is one file with no external URLs, and its content policy blocks network requests
- [ ] 6.2 The page contains no model IDs; `key.json` is a separate file and is never embedded
- [ ] 6.3 A/B order is random per item and reproducible from the seed in the key
- [ ] 6.4 Grading notes stay hidden until a choice is made
- [ ] 6.5 Progress survives a reload; "Download grades" produces a file that `fe grade ingest` accepts
- [ ] 6.6 Ingest stores the grades and maps choices back to models through the key
- [ ] 6.7 Ingest rejects an unknown grading ID, an unknown pair, a bad choice and a repeated pair
- [ ] 6.8 HTML in a model output is escaped
- [ ] 6.9 Tasks without an output from both models are left out and listed

### Step 7: scoring and report

- [ ] 7.1 17 wins of 24 gives p < 0.05; 16 of 24 does not
- [ ] 7.2 The Wilson interval matches a hand-computed value
- [ ] 7.3 Ties are excluded; zero decided pairs gives an undefined score, not a crash
- [ ] 7.4 Brier score and skill over consensus match hand-computed values
- [ ] 7.5 Bootstrap intervals are reproducible
- [ ] 7.6 `fe report` writes Markdown and JSON with one row per capability (score, interval, n, models, change) and the spend
- [ ] 7.7 A Brier score with fewer than 50 forecasts is marked as not yet reportable

### Step 8: forecast record

- [ ] 8.1 `fe forecast add` works from manual entry and from a task output
- [ ] 8.2 `fe forecast resolve` records the outcome; `fe forecast list --due` shows what is due
- [ ] 8.3 Three synthetic forecasts are added, resolved and scored
- [ ] 8.4 A probability outside 0 to 1 is rejected; resolving twice is refused; an unknown ID is an error
- [ ] 8.5 Other records are unchanged when one is resolved

### Across all steps

- [ ] X.1 `fe privacy-check` passes against the real denylist and IDs
- [ ] X.2 No test touches the network or reads the real data path
- [ ] X.3 Nothing in the data repo was written or changed during this build

## Review

(Filled in at the end.)
