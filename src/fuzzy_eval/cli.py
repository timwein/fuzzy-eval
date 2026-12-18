"""Command-line entry point: `fe`."""

from __future__ import annotations

from collections import Counter

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from fuzzy_eval import __version__, privacy
from fuzzy_eval.config import DATA_ENV, EXAMPLES_DIR, REPO_ROOT, ConfigError
from fuzzy_eval.io.data_repo import DataPathError, DataRepo, data_dir_from_env, open_data_repo
from fuzzy_eval.schemas.tasks import TaskStatus
from fuzzy_eval.validation import NOT_BUILT, Loaded, load_data

app = typer.Typer(name="fe", no_args_is_help=True, add_completion=False)


def fail(message: str, code: int = 1) -> typer.Exit:
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    return typer.Exit(code)


def console() -> Console:
    # Built per call so output follows the current stdout. Task text is never markup.
    return Console(highlight=False, markup=False)


def open_repo() -> DataRepo:
    try:
        return open_data_repo()
    except DataPathError as exc:
        raise fail(str(exc)) from exc


def describe(repo: DataRepo) -> str:
    if repo.root == EXAMPLES_DIR:
        return f"examples/ ({DATA_ENV} is not set, so only the synthetic examples are available)"
    return str(repo.root)


def print_issues(loaded: Loaded) -> None:
    for issue in loaded.issues:
        typer.secho(f"issue: {issue}", fg=typer.colors.RED)


@app.callback()
def main() -> None:
    """Run, grade and score hard-to-grade model evaluations."""


@app.command()
def version() -> None:
    """Print the harness version."""
    typer.echo(__version__)


@app.command("privacy-check")
def privacy_check(
    staged: bool = typer.Option(
        False, "--staged", help="Check staged changes only (what the pre-commit hook runs)."
    ),
    install_hook: bool = typer.Option(
        False, "--install-hook", help="Install the check as this repository's pre-commit hook."
    ),
) -> None:
    """Fail if this repository contains private paths, IDs or denylisted terms."""
    try:
        if install_hook:
            typer.echo(f"Installed pre-commit hook: {privacy.install_hook(REPO_ROOT)}")
            return
        try:
            data_dir = data_dir_from_env()
        except DataPathError as exc:
            raise fail(str(exc)) from exc
        terms = privacy.PrivateTerms.load(data_dir)
        findings, checked = privacy.check_repo(REPO_ROOT, terms, staged=staged)
    except ConfigError as exc:
        raise fail(str(exc), code=2) from exc

    for finding in findings:
        typer.echo(str(finding))
    scope = "staged files" if staged else "files"
    if data_dir is None:
        typer.echo(f"note: {DATA_ENV} is not set, so no denylist or private IDs were checked")
    if findings:
        noun = "finding" if len(findings) == 1 else "findings"
        typer.secho(
            f"privacy-check FAILED: {len(findings)} {noun} in {checked} {scope}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(f"privacy-check passed: {checked} {scope}, no findings")


@app.command()
def validate() -> None:
    """Check the manifest, the task files and the snapshot hashes."""
    repo = open_repo()
    loaded = load_data(repo)
    out = console()
    out.print(f"Data: {describe(repo)}")

    order = [status.value for status in TaskStatus]
    table = Table(box=box.SIMPLE_HEAD)
    for column in ("Task", "Capability", "Method", "Status", "Inputs ready", "Can run"):
        table.add_column(column)
    markable = []
    for task in sorted(loaded.tasks, key=lambda t: (order.index(t.status.value), t.key)):
        blockers = loaded.blockers(task)
        ready = sum(1 for i in task.inputs if i in loaded.inputs and loaded.inputs[i].usable)
        if task.status is TaskStatus.NEEDS_INPUTS and len(blockers) == 1:
            markable.append(task.label)
        table.add_row(
            task.label,
            task.capability.value,
            task.grading.method.value,
            task.status.value,
            f"{ready}/{len(task.inputs)}",
            "no" if blockers else "yes",
        )
    out.print(table)

    counts = Counter(task.status.value for task in loaded.tasks)
    by_status = ", ".join(f"{counts[status]} {status}" for status in order if counts[status])
    out.print(f"{len(loaded.tasks)} tasks by status: {by_status or 'none'}")
    usable = sum(1 for check in loaded.inputs.values() if check.usable)
    out.print(f"{usable} of {len(loaded.inputs)} inputs are snapshotted with a matching hash")
    if markable:
        out.print("Inputs complete; set `status: ready` to include in runs: " + ", ".join(markable))
    for path in loaded.not_validated:
        out.print(f"{path}: {NOT_BUILT}")
    if loaded.issues:
        print_issues(loaded)
        noun = "issue" if len(loaded.issues) == 1 else "issues"
        raise fail(f"validation found {len(loaded.issues)} {noun}")
    out.print("No issues.")
