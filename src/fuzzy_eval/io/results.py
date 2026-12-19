"""Reading and writing files under the data repo's results/ directory."""

from __future__ import annotations

import datetime as dt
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


def jsonl_lines(text: str) -> list[str]:
    """The lines of a JSON Lines file, blank ones included, so it can be written back as read.

    Only a line feed ends a line. `str.splitlines` also breaks at U+2028, U+2029 and U+0085,
    which sit unescaped inside a JSON string: a model output holding one would be cut in two.
    """
    return text.removesuffix("\n").split("\n")


def read_jsonl(path: Path, model: type[Model]) -> list[Model]:
    try:
        lines = jsonl_lines(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ResultsError(f"{path} not found") from exc
    except UnicodeDecodeError as exc:
        raise ResultsError(f"{path} is not valid UTF-8: {exc}") from exc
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


def _readable_records(path: Path) -> tuple[list[RunRecord], str | None]:
    """The records in the file that can be read, and what to say about any lines that cannot."""
    try:
        # A write cut off inside a character must not cost the lines before it.
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [], f"{path}: cannot be read ({exc})"
    records: list[RunRecord] = []
    bad: list[int] = []
    lines = jsonl_lines(text)
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            records.append(RunRecord.model_validate_json(line))
        except ValidationError:
            bad.append(number)
    if not bad:
        return records, None
    problem = (
        f"{path}: line {bad[0]} cannot be read as a record"
        if len(bad) == 1
        else f"{path}: {len(bad)} lines cannot be read as records, the first at line {bad[0]}"
    )
    if bad[-1] == len(lines) and not text.endswith("\n"):
        problem += (
            f". The file ends partway through line {bad[-1]}, as it does when a run is stopped "
            "while writing; delete that line"
        )
    return records, problem


def frozen_prompts(
    results_dir: Path,
) -> tuple[dict[tuple[str, int], tuple[str, str]], list[str]]:
    """For each task version that has run: the hash of the prompt it ran with, and the run.

    The first real run to get an output from a task version freezes its prompt. A mock run
    or a failed call produced nothing a later run could be compared with, so neither counts.

    The second value says what could not be read, one message per file. Every record that
    can be read is used, so one damaged file does not hide the others. A prompt frozen only
    by what was lost goes unnoticed, though, so a caller about to spend money should not go
    on while that list has anything in it.
    """
    runs_dir = results_dir / "runs"
    unreadable: list[str] = []
    real_runs: list[tuple[dt.datetime, Path]] = []
    for directory in sorted(runs_dir.iterdir()) if runs_dir.is_dir() else []:
        summary_path, records_path = directory / "run.json", directory / "records.jsonl"
        unknown = "it is not known whether that run was a mock"
        if not summary_path.is_file():
            if records_path.is_file():
                unreadable.append(
                    f"{directory}: has records but no run.json, so they were not used: {unknown}"
                )
            continue
        try:
            summary = read_json(summary_path, RunSummary)
        except ResultsError:
            unreadable.append(
                f"{summary_path}: cannot be read as a run summary, so its records were not "
                f"used: {unknown}"
            )
            continue
        if not summary.config.mock and records_path.is_file():
            real_runs.append((summary.created_at, directory))

    frozen: dict[tuple[str, int], tuple[str, str]] = {}
    for _, directory in sorted(real_runs):  # oldest first
        # The records are read from where the summary was found, and the run is named as its
        # directory is: a run directory that was renamed still freezes what it ran.
        records, problem = _readable_records(directory / "records.jsonl")
        if problem:
            unreadable.append(problem)
        for record in records:
            if record.error is None:
                key = (record.task_id, record.task_version)
                frozen.setdefault(key, (record.prompt_sha256, directory.name))
    return frozen, unreadable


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
