# CLAUDE.md

Standing rules for working in this repository. Read this first in every session.

## What this repo is

`fuzzy-eval` is a harness for measuring language-model progress on hard-to-grade capabilities: explanation, epistemics, hypothesis generation, research taste, organizational read, multi-order reasoning, market and macro judgment, and self-verification.

This repo holds **code only**. The task sets, input documents and results that the owner (Tim) actually scores are **private** and live in a separate repository, `fuzzy-eval-private`, whose path is given by the environment variable `FUZZY_EVAL_DATA`. This repo is meant to be shareable. Nothing private ever enters it.

Read `SPEC.md` for the design and `PHASE1.md` for the current build. For product intent and background, read `$FUZZY_EVAL_DATA/docs/PRD.md` if it exists. The PRD explains why; `SPEC.md` is the source of truth for how. If they disagree, ask.

## Hard rules

1. **No private data in this repo.** Never copy a task, prompt, input document, model output, grade, transcript, name, company, or chat link from `$FUZZY_EVAL_DATA` into any file here, including tests, fixtures, examples, docstrings, commit messages and logs. Tests use the synthetic tasks in `examples/` only. If you are unsure whether something is private, treat it as private and ask.
2. **Results never live in this repo.** All run outputs, grades and reports are written under `$FUZZY_EVAL_DATA/results/`. `results/` is in `.gitignore` here as a backstop, not as the plan.
3. **No memory, no hidden context.** Every model call is built only from the task's frozen inputs, the versioned system prompt, and the task prompt. No conversation history from other tasks, no user profile, no retrieval of past outputs. Each task call is independent unless the module explicitly defines a multi-turn protocol (pushback, Slack scenario).
4. **Frozen inputs.** Input files are snapshots. Never edit them. Every input has a SHA-256 in the manifest; refuse to run a task whose input hash doesn't match.
5. **Prompts are immutable once run.** A task's prompt, inputs list and grading spec are frozen after its first run. Any change means a new task version (`version: 2`), never an in-place edit. Comparisons only happen within the same task version.
6. **Exact model IDs.** Always call models by exact API model ID from `config/models.yaml`. Record the ID returned by the API in every run record. Never use aliases that silently move.
7. **Every output is traceable.** Each run record stores the harness git SHA, prompt hash, inputs hash, model ID, parameters, tool setting, token usage and cost.
8. **Judges differ from the model under test.** When a model grades outputs against an answer key, it must not be the same model ID as the one being graded. Log the judge model with every judgment.
9. **Never score market tasks on trading returns.** Score against consensus and calibration only.

## Conventions

- Python 3.11+, managed with `uv`. Package name `fuzzy_eval`, command-line entry point `fe` (Typer).
- Data models in Pydantic v2. Task files are YAML; run records are JSON Lines; reports are Markdown plus JSON.
- Anthropic Python SDK for model calls. Check the current API documentation for model IDs, tool names (web search, code execution), prompt caching and batch processing before relying on memory.
- `ruff` for lint and format, `pytest` for tests. All tests must pass offline using the mock client; no test may call a real API or read `$FUZZY_EVAL_DATA`.
- Small, reviewable commits. Commit messages describe code changes, never task content.

## Before you finish a change

- `uv run ruff check . && uv run pytest`
- `uv run fe privacy-check` passes (see SPEC: privacy guard).
- If you changed a schema, update `SPEC.md` and the example tasks in the same change.

## When to stop and ask

- Anything that would touch, move or delete files in `$FUZZY_EVAL_DATA` other than writing new results.
- Spending: any real run whose estimated cost (`fe cost estimate`) exceeds the `max_run_usd` in config.
- Any change to scoring formulas in `SPEC.md`.
