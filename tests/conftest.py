"""Shared fixtures. Every test runs offline and without the private data repo."""

from __future__ import annotations

import copy
import datetime as dt
import json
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
from fuzzy_eval.runner.client import ModelResponse
from fuzzy_eval.runner.mock import MockClient
from fuzzy_eval.schemas.forecasts import Forecast
from fuzzy_eval.schemas.grades import GradingKey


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
    # Typer forces a colour terminal on GitHub Actions, which puts escape codes inside the
    # option names that tests look for. A dumb terminal keeps CLI output plain everywhere.
    monkeypatch.setenv("TERM", "dumb")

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


def side_by_side_tasks(data: DataRepo, count: int) -> None:
    """Replace the examples with `count` side-by-side tasks, each with its own prompt."""

    def change(tasks: list) -> None:
        template = tasks[0]
        tasks.clear()
        for number in range(1, count + 1):
            task = copy.deepcopy(template)
            task["id"] = f"T{number:02d}"
            task["prompt"] = f"Question {number}: is the harbor route worth keeping?\n"
            task["grading"]["notes"] = f"Notes for question {number}: recompute 18 x 24."
            tasks.append(task)

    rewrite_yaml(data.tasks_dir / "battery.yaml", change)


def grades_file(path: Path, key: GradingKey, choices: dict[str, str], **extra) -> Path:
    """What the page's Download button writes, for the given choice per pair."""
    document = {
        "grading_id": key.grading_id,
        "created_at": "2026-12-18T12:00:00.000Z",
        "grader": "tim",
        "items": [
            {
                "pair_id": item.pair_id,
                "task_id": item.task_id,
                "choice": choices[item.pair_id],
                "reason": f"because {item.pair_id}",
                "seconds_spent": 42.5,
            }
            for item in key.items
            if item.pair_id in choices
        ],
        **extra,
    }
    path.write_text(json.dumps(document))
    return path


def forecast(index: int, probability: float, outcome: int | None, **fields) -> Forecast:
    values = {
        "forecast_id": f"f-{index:03d}",
        "created_at": dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
        "source": "chat",
        "model_id": "claude-opus-5-5",
        "question": f"Synthetic question {index}?",
        "resolution_date": dt.date(2027, 1, 11),
        "resolution_source": "synthetic",
        "probability": probability,
        "tools": "off",
        "resolved_outcome": outcome,
        **fields,
    }
    return Forecast(**values)


class Scripted(MockClient):
    """A mock whose answers the test chooses, per task and model."""

    def __init__(self, answers: dict[tuple[str, str], tuple[str | None, str]]) -> None:
        super().__init__()
        self.answers = answers

    def send(self, request: dict) -> ModelResponse:
        response = super().send(request)
        prompt = request["messages"][0]["content"][-1]["text"]
        for (question, model), (text, stop_reason) in self.answers.items():
            if prompt.startswith(question) and request["model"] == model:
                return ModelResponse(response.model, text or "", stop_reason, response.usage, [])
        return response
