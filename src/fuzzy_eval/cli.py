"""Command-line entry point: `fe`."""

from __future__ import annotations

import typer

from fuzzy_eval import __version__

app = typer.Typer(name="fe", no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """Run, grade and score hard-to-grade model evaluations."""


@app.command()
def version() -> None:
    """Print the harness version."""
    typer.echo(__version__)
