# fuzzy-eval

A small harness for tracking how language models improve on hard-to-grade work: explaining complex solutions so humans can check them, calibrated judgment, hypothesis generation, research taste, reading organizations, multi-order reasoning, market judgment, and catching their own errors.

Public benchmarks reward what is easy to grade. This harness is built for a private test set drawn from your own work, graded blind and side by side, or against outcomes that resolve after the model answered.

## How it is organized

- **This repo:** code, configuration, synthetic examples. Shareable.
- **Your data repo (private):** your tasks, input documents and results. Point the harness at it with `FUZZY_EVAL_DATA=/path/to/your-private-repo`. Keep it private: a test set that ends up public ends up in training data.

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
```

The harness reads both variables from the shell environment; it does not read a `.env` file.

`fe privacy-check --install-hook` installs two git hooks. One checks the files you are about to commit and the other checks the commit message, for anything from your private data repo. Run it again after pulling a change to the hooks. Pull request titles and descriptions are not checked by either; read those yourself. Neither are commits made by `git cherry-pick`, `git revert`, `git rebase` or `git am`, or with `--no-verify`. The hooks read `FUZZY_EVAL_DATA` from the environment git runs in: where it is not set, as in some editors and git apps, they check paths only and print a note.

See `SPEC.md` for the design and `examples/` for task formats.
