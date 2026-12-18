"""The privacy guard, exercised on throwaway git repos with a synthetic data directory."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import git
from fuzzy_eval import privacy
from fuzzy_eval.cli import app
from fuzzy_eval.config import REPO_ROOT

TERM = "Zorblatt Industries"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A stand-in for the private data repo, holding only invented names."""
    root = tmp_path / "private-data"
    (root / "tasks").mkdir(parents=True)
    (root / "inputs").mkdir()
    (root / "privacy").mkdir()
    (root / "tasks" / "battery.yaml").write_text("- id: ZQ7\n  version: 1\n")
    # A draft shape: IDs nested inside a mapping rather than a top-level list.
    (root / "tasks" / "replay.yaml").write_text("cases:\n  - {id: RX9, label: draft}\n")
    (root / "inputs" / "MANIFEST.yaml").write_text("- id: zeta_memo_v3\n  kind: document\n")
    (root / "privacy" / "denylist.txt").write_text(f"{TERM}\nQuuxley\n")
    return root


@pytest.fixture
def terms(data_dir: Path) -> privacy.PrivateTerms:
    return privacy.PrivateTerms.load(data_dir)


def rules(repo: Path, terms: privacy.PrivateTerms, **kwargs: bool) -> list[tuple[str, str]]:
    findings, _ = privacy.check_repo(repo, terms, **kwargs)
    return [(finding.path, finding.rule) for finding in findings]


def test_clean_repo_passes(git_repo, terms):
    (git_repo / "notes.md").write_text("Nothing private here.\n")
    git(git_repo, "add", "-A")
    findings, checked = privacy.check_repo(git_repo, terms)
    assert findings == []
    assert checked == 2  # notes.md and .gitignore


def test_denylisted_term_fails(git_repo, terms):
    (git_repo / "notes.md").write_text(f"line one\nWe met {TERM} last week.\n")
    git(git_repo, "add", "-A")
    findings, _ = privacy.check_repo(git_repo, terms)
    assert [(f.path, f.line, f.rule, f.detail) for f in findings] == [
        ("notes.md", 2, "denylist", TERM)
    ]


@pytest.mark.parametrize(
    "text",
    ["zorblatt industries", "ZORBLATT  INDUSTRIES", "Zorblatt\nIndustries", "(quuxley)"],
)
def test_denylist_ignores_case_and_spacing(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == [("a.txt", "denylist")]


@pytest.mark.parametrize("text", ["Quuxleys", "preQuuxley", "Zorblatt", "Quuxley_2"])
def test_denylist_matches_whole_words_only(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == []


def test_path_under_the_data_directory_fails(git_repo, terms, data_dir):
    (git_repo / "a.py").write_text(f'TASKS = "{data_dir}/tasks/battery.yaml"\n')
    (git_repo / "b.py").write_text(f'ROOT = "{data_dir}"\n')
    assert rules(git_repo, terms) == [("a.py", "data-path"), ("b.py", "data-path")]


def test_sibling_directory_with_a_longer_name_passes(git_repo, terms, data_dir):
    (git_repo / "a.py").write_text(f'OTHER = "{data_dir}-archive/file"\n')
    assert rules(git_repo, terms) == []


def test_home_relative_spelling_of_the_data_path_fails(git_repo, tmp_path, monkeypatch):
    home = tmp_path / "home"
    data = home / "code" / "eval-data"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    (git_repo / "README.md").write_text("export FUZZY_EVAL_DATA=~/code/eval-data\n")
    assert rules(git_repo, privacy.PrivateTerms.load(data)) == [("README.md", "data-path")]


@pytest.mark.parametrize("private_id", ["ZQ7", "RX9", "zeta_memo_v3"])
def test_private_task_and_input_ids_fail(git_repo, terms, private_id):
    (git_repo / "test_x.py").write_text(f'run("{private_id}")\n')
    assert rules(git_repo, terms) == [("test_x.py", "private-id")]


@pytest.mark.parametrize("text", ["zq7", "ZQ70", "AZQ7", "ZQ7_old", "zeta_memo_v30"])
def test_private_ids_match_exact_tokens_only(git_repo, terms, text):
    (git_repo / "a.txt").write_text(text)
    assert rules(git_repo, terms) == []


def test_ids_too_short_to_be_a_signal_are_not_used():
    terms = privacy.PrivateTerms(ids=["A", "7", "42", "ZQ"])
    assert terms.ids == {"ZQ"}


def test_no_data_directory_checks_structure_only(git_repo):
    terms = privacy.PrivateTerms.load(None)
    assert terms.empty
    (git_repo / "notes.md").write_text(f"{TERM} and ZQ7\n")
    assert rules(git_repo, terms) == []


def test_untracked_files_are_checked_and_ignored_files_are_not(git_repo, terms):
    (git_repo / "new.md").write_text(TERM)
    (git_repo / "results").mkdir()
    (git_repo / "results" / "out.json").write_text(TERM)
    assert rules(git_repo, terms) == [("new.md", "denylist")]


def test_tracked_results_and_env_files_fail_without_any_private_data(git_repo):
    (git_repo / "results").mkdir()
    (git_repo / "results" / "out.json").write_text("{}")
    (git_repo / ".env").write_text("KEY=value\n")
    (git_repo / "fuzzy-eval-private.txt").write_text("x")
    git(git_repo, "add", "-f", "results/out.json", ".env", "fuzzy-eval-private.txt")
    assert rules(git_repo, privacy.PrivateTerms()) == [
        (".env", "env-file"),
        ("fuzzy-eval-private.txt", "private-path"),
        ("results/out.json", "results-path"),
    ]


def test_staged_mode_reads_the_index_not_the_working_copy(git_repo, terms):
    target = git_repo / "notes.md"
    target.write_text(TERM)
    git(git_repo, "add", "notes.md")
    target.write_text("cleaned up afterwards\n")
    assert rules(git_repo, terms, staged=True) == [("notes.md", "denylist")]

    git(git_repo, "add", "notes.md")
    target.write_text(TERM)  # dirty again, but not staged
    assert rules(git_repo, terms, staged=True) == []


def test_staged_mode_checks_only_what_is_about_to_be_committed(git_repo, terms):
    (git_repo / "old.md").write_text(TERM)
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "--quiet", "-m", "seed")
    (git_repo / "new.md").write_text("fine\n")
    git(git_repo, "add", "new.md")
    assert rules(git_repo, terms, staged=True) == []
    assert rules(git_repo, terms) == [("old.md", "denylist")]


def test_hook_installs_and_is_left_alone_when_foreign(git_repo):
    hook = privacy.install_hook(git_repo)
    assert hook == git_repo / ".git" / "hooks" / "pre-commit"
    assert privacy.HOOK_MARKER in hook.read_text()
    assert hook.stat().st_mode & stat.S_IXUSR
    assert privacy.install_hook(git_repo) == hook  # reinstalling our own hook is fine

    hook.write_text("#!/bin/sh\necho someone else's hook\n")
    with pytest.raises(privacy.PrivacyError, match="already exists"):
        privacy.install_hook(git_repo)
    assert "someone else" in hook.read_text()


def test_hook_does_nothing_in_a_checkout_without_the_harness(git_repo):
    privacy.install_hook(git_repo)
    (git_repo / "notes.md").write_text(TERM)
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "--quiet", "-m", "no harness here, so the hook steps aside")
    assert git(git_repo, "log", "--oneline").count("\n") == 1


def test_hook_blocks_the_commit_when_the_check_fails(git_repo, tmp_path):
    """With the harness present, the hook's exit status is the check's exit status."""
    privacy.install_hook(git_repo)
    (git_repo / "src" / "fuzzy_eval").mkdir(parents=True)
    (git_repo / "src" / "fuzzy_eval" / "privacy.py").write_text("# stand-in\n")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_uv = fake_bin / "uv"
    fake_uv.write_text('#!/bin/sh\necho "$@" > "$UV_ARGS_FILE"\nexit "$UV_EXIT"\n')
    fake_uv.chmod(0o755)
    args_file = tmp_path / "uv-args"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "UV_ARGS_FILE": str(args_file),
    }
    git(git_repo, "add", "-A")

    def commit(exit_code: str) -> int:
        return subprocess.run(
            ["git", "-C", str(git_repo), "commit", "--quiet", "-m", "x"],
            env={**env, "UV_EXIT": exit_code},
            capture_output=True,
        ).returncode

    assert commit("1") != 0
    assert args_file.read_text().split() == ["run", "--quiet", "fe", "privacy-check", "--staged"]
    assert commit("0") == 0


def test_cli_passes_on_this_repo_without_a_data_directory():
    """The CI case: no private data, so only the structural rules apply."""
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 0, result.output
    assert "no findings" in result.output
    assert "FUZZY_EVAL_DATA is not set" in result.output


def test_cli_fails_and_names_the_file(monkeypatch, git_repo, data_dir):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(data_dir))
    monkeypatch.setattr("fuzzy_eval.cli.REPO_ROOT", git_repo)
    (git_repo / "notes.md").write_text(TERM)
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 1
    assert "notes.md:1: denylist" in result.output


def test_cli_refuses_a_data_directory_inside_this_repo(monkeypatch):
    monkeypatch.setenv("FUZZY_EVAL_DATA", str(REPO_ROOT / "examples"))
    result = CliRunner().invoke(app, ["privacy-check"])
    assert result.exit_code == 1
    assert "inside this repository" in result.output
