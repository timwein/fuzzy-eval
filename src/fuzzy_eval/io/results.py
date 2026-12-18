"""Reading and writing files under the data repo's results/ directory."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from fuzzy_eval.config import ConfigError
from fuzzy_eval.schemas.runs import RunRecord, RunSummary

Model = TypeVar("Model", bound=BaseModel)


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


def stored_request(results_dir: Path, run_id: str, sha256: str) -> dict:
    path = run_dir(results_dir, run_id) / "requests" / f"{sha256}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ResultsError(f"{path} not found") from exc
