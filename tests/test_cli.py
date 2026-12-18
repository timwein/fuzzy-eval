from typer.testing import CliRunner

from fuzzy_eval import __version__
from fuzzy_eval.cli import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Commands" in result.output
    assert "version" in result.output


def test_version():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__


def test_cli_output_stays_plain_when_typer_forces_a_terminal(monkeypatch):
    # Typer does this itself on GitHub Actions. The tests' dumb terminal must still win, or
    # a test that looks for an option name passes locally and fails in CI.
    monkeypatch.setattr("typer.rich_utils.FORCE_TERMINAL", True)
    result = runner.invoke(app, ["forecast", "resolve", "f-1", "--outcome", "2"])
    assert result.exit_code == 2
    assert "\x1b" not in result.output and "--outcome" in result.output
