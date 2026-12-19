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

`fe privacy-check --install-hook` installs three git hooks that look for anything from your private data repo. Two run when you commit: one checks the files you are about to commit and the other checks the commit message. The third runs when you push. It asks the remote what it already has, then checks every commit the push would add, so a commit made by `git cherry-pick`, `git revert`, `git rebase` or `git am`, or with `git commit --no-verify`, is checked before it leaves your machine. A push is stopped when the remote cannot be reached for that question. Run the install again after pulling a change to the hooks.

The hooks read `FUZZY_EVAL_DATA` from the environment git runs in. Where it is not set, as in some editors and git apps, they stop the commit or the push and say so: set the variable there, or use a terminal that has it. They also stop when git is started with `--git-dir` or `--work-tree` in a way that hides where the working tree is: run git from inside it. Three things are still yours to read: pull request titles and descriptions, anything you write on the hosting site, and whatever you push with `git push --no-verify` or with a git client that does not run hooks.

See `SPEC.md` for the design and `examples/` for task formats.
