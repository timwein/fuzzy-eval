# PHASE1: build plan

Goal: a working harness that runs the task battery on two models, produces a blind grading page, scores the result, and keeps a forecast record. Phase 1 ends with a Haiku-versus-Opus sanity check: if the eval can't tell a small model from a frontier one, it is broken.

Work through the steps in order. Each step lists what "done" means. Do not start a step until the previous one's tests pass.

## Step 1: Scaffold

- `uv` project, package `fuzzy_eval`, Typer entry point `fe`, ruff, pytest.
- `.gitignore` covers `results/`, `.env`, and any path containing `fuzzy-eval-private`.
- GitHub Actions: lint and tests only, on `examples/` data, no secrets.

Done when: `uv run fe --help` works; CI passes on an empty test.

## Step 2: Config, data path, privacy guard

- `config/models.yaml` with exact model IDs for the current Claude Haiku, Sonnet, Opus and Fable models (confirm against the API's model list), plus per-million-token prices used by the cost estimator.
- `config/defaults.yaml`: `max_tokens`, default samples, `max_run_usd: 35` for phase 1.
- `FUZZY_EVAL_DATA` resolution; clear error if it points inside this repo.
- `fe privacy-check` and a pre-commit hook (SPEC section 3).

Done when: a test proves `privacy-check` fails on a file containing a denylisted term and on a path under the data directory, and passes otherwise.

## Step 3: Schemas and validation

- Pydantic models for task, input manifest, run record, grades and forecasts (SPEC section 4).
- `fe validate` loads the manifest and every task file whose `module` is built (phase 1: `battery` only, from `tasks/battery.yaml`), checks the rules in SPEC 4.1, and prints a table of tasks by status.
- The other files in the data repo's `tasks/` (replay, pushback, adversarial, events, forecasts) and `framework/` use draft shapes for later phases. The validator lists them as "not validated: module not built yet" and does not fail on them. Do not reshape those files in phase 1.
- Write 3 synthetic example tasks in `examples/tasks/` (one side-by-side, one answer-key, one forecast) with synthetic inputs.

Done when: validation catches a duplicate ID, a missing input, a hash mismatch and a missing answer key (one test each).

## Step 4: Snapshots

- `fe snapshot add <input_id> <file>` copies the file into the data repo's `inputs/`, computes SHA-256, sets `status: ready` and `snapshot_date`.
- Tasks whose inputs aren't all ready are skipped by the runner with a clear list.

Done when: a test adds a synthetic input, changes one byte of it, and confirms the runner refuses the dependent task.

## Step 5: Runner

- Context assembly, system prompt template, tool settings, samples, retries, prompt caching, cost tracking and stop-at-cap (SPEC section 5).
- Writes run records and `run.json` under `$FUZZY_EVAL_DATA/results/runs/<run_id>/`.
- Mock client for tests; `--dry-run` prints the exact request without sending.

Done when: an offline test runs the example suite on two mock models and the records contain every field in SPEC 4.3; `--dry-run` output shows no content beyond the system prompt, inputs and task prompt.

## Step 6: Blind grading page

- `fe grade build` and `fe grade ingest` (SPEC section 6.1). One self-contained HTML file, random A/B order per item, notes revealed after the choice, local-storage progress, grades download.
- The key file is never embedded in the page.

Done when: a test builds a page from mock outputs, confirms the page source doesn't contain model IDs, and ingests a synthetic grades file correctly mapped back through the key.

## Step 7: Scoring and report

- Side-by-side win rate, Wilson interval, one-sided binomial test.
- Brier score and skill over consensus.
- `fe report` writes Markdown and JSON per SPEC section 8.

Done when: unit tests reproduce known values (17 wins of 24 with no ties gives p < 0.05; 16 of 24 does not; a hand-computed Brier example).

## Step 8: Forecast record

- `fe forecast add` (from a task output or manual entry), `fe forecast resolve`, `fe forecast list --due`.

Done when: a test adds, resolves and scores three synthetic forecasts.

## Step 9: Sanity run (real API; owner present)

1. Owner snapshots inputs for the battery tasks marked `phase1: true` in `tasks/battery.yaml`. At least 8 tasks must be ready.
2. `fe cost estimate`, then `fe run --suite battery --models haiku,opus --tools none` on the ready tasks.
3. `fe grade build --compare haiku opus`; the owner grades blind (about 15 minutes).
4. `fe score` and `fe report`.

Done when: Opus wins at least 75% of the non-tie pairs. With only 8 to 10 tasks this is a sanity check, not a statistical test; run 3 samples per task (`--n 3`) and grade the first sample, keeping the others for later variance checks. If it doesn't, stop and investigate before phase 2. Likely causes are tasks that are too easy, inputs missing from context, or grading notes leaking.

## Out of scope for phase 1

Explanation round, weak-reader proxy, backtests, Slack scenario, replay, pushback, events, adversarial reading, monthly orchestration. Keep their schema fields valid, but don't build their modules yet.
