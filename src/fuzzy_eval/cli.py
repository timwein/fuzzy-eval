"""Command-line entry point: `fe`."""

from __future__ import annotations

import typer

from fuzzy_eval import __version__, privacy
from fuzzy_eval.config import DATA_ENV, REPO_ROOT, ConfigError
from fuzzy_eval.io.data_repo import DataPathError, data_dir_from_env

app = typer.Typer(name="fe", no_args_is_help=True, add_completion=False)


def fail(message: str, code: int = 1) -> typer.Exit:
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    return typer.Exit(code)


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
