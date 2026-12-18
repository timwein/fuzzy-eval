"""Shared fixtures. Every test runs offline and without the private data repo."""

from __future__ import annotations

import shutil
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

from fuzzy_eval.config import EXAMPLES_DIR
from fuzzy_eval.io.data_repo import DataRepo


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may read the private data repo, use an API key, or open a connection."""
    for name in ("FUZZY_EVAL_DATA", "FUZZY_EVAL_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # Keep git calls pointed at the repos the tests create, with no personal configuration.
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(name, "Test")
    for name in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(name, "test@example.invalid")

    def refuse(*args: object, **kwargs: object) -> None:
        raise RuntimeError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """An empty git repository standing in for this one."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet")
    (repo / ".gitignore").write_text("results/\n.env\n")
    return repo


@pytest.fixture
def data(tmp_path: Path) -> DataRepo:
    """A private-style data repo outside this one, seeded with a copy of the examples."""
    root = tmp_path / "data"
    shutil.copytree(EXAMPLES_DIR, root)
    return DataRepo(root)


def rewrite_yaml(path: Path, change: Callable[[Any], None]) -> None:
    """Load a YAML file, let the test change it, and write it back."""
    yaml = YAML(typ="safe")
    document = yaml.load(path.read_text())
    change(document)
    with path.open("w") as handle:
        yaml.dump(document, handle)
