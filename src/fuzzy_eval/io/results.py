"""Reading and writing files under the data repo's results/ directory."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Collection
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from fuzzy_eval.config import ConfigError
from fuzzy_eval.schemas.runs import RunRecord, RunSummary

Model = TypeVar("Model", bound=BaseModel)

#: Run and grading IDs become directory names, so they are restricted to a safe alphabet.
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class ResultsError(ConfigError):
    """A results file is missing or unreadable."""


def write_json(path: Path, model: BaseModel) -> None:
    """Write a model as JSON, replacing the file in one step so a crash cannot leave half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path, model: type[Model]) -> Model:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ResultsError(f"{path} not found") from exc
    except ValidationError as exc:
        raise ResultsError(f"{path} is not a valid {model.__name__}: {exc}") from exc


def read_jsonl(path: Path, model: type[Model]) -> list[Model]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ResultsError(f"{path} not found") from exc
    try:
        return [model.model_validate_json(line) for line in lines if line.strip()]
    except ValidationError as exc:
        raise ResultsError(f"{path}: a line is not a valid {model.__name__}: {exc}") from exc


def run_dir(results_dir: Path, run_id: str) -> Path:
    return results_dir / "runs" / run_id


def read_run(results_dir: Path, run_id: str) -> tuple[RunSummary, list[RunRecord]]:
    directory = run_dir(results_dir, run_id)
    if not directory.is_dir():
        raise ResultsError(f"run {run_id} not found under {results_dir / 'runs'}")
    summary = read_json(directory / "run.json", RunSummary)
    return summary, read_jsonl(directory / "records.jsonl", RunRecord)


def list_runs(results_dir: Path) -> list[RunSummary]:
    """Every run's summary, oldest first."""
    runs_dir = results_dir / "runs"
    if not runs_dir.is_dir():
        return []
    summaries = [read_json(path, RunSummary) for path in sorted(runs_dir.glob("*/run.json"))]
    return sorted(summaries, key=lambda summary: summary.created_at)


def frozen_prompts(results_dir: Path) -> dict[tuple[str, int], tuple[str, str]]:
    """For each task version that has run: the hash of the prompt it ran with, and the run.

    The first real run to get an output from a task version freezes its prompt. A mock run
    or a failed call produced nothing a later run could be compared with, so neither counts.
    """
    frozen: dict[tuple[str, int], tuple[str, str]] = {}
    for summary in list_runs(results_dir):  # oldest first
        records = run_dir(results_dir, summary.run_id) / "records.jsonl"
        if summary.config.mock or not records.is_file():
            continue
        for record in read_jsonl(records, RunRecord):
            if record.error is None:
                key = (record.task_id, record.task_version)
                frozen.setdefault(key, (record.prompt_sha256, summary.run_id))
    return frozen


def find_run(
    results_dir: Path, run_id: str | None, model_ids: Collection[str] = ()
) -> tuple[RunSummary, list[RunRecord]]:
    """The named run, or with no name the latest real run that includes every listed model."""
    if run_id is not None:
        if not SAFE_ID.fullmatch(run_id):
            raise ResultsError(f"{run_id!r} is not a run ID")
        return read_run(results_dir, run_id)
    for summary in reversed(list_runs(results_dir)):
        ran = {model.id for model in summary.config.models}
        if not summary.config.mock and ran.issuperset(model_ids):
            return read_run(results_dir, summary.run_id)
    wanted = f" with {' and '.join(model_ids)}" if model_ids else ""
    raise ResultsError(f"no real run{wanted} was found under {results_dir / 'runs'}; pass --run")


def stored_request(results_dir: Path, run_id: str, sha256: str) -> dict:
    path = run_dir(results_dir, run_id) / "requests" / f"{sha256}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ResultsError(f"{path} not found") from exc
