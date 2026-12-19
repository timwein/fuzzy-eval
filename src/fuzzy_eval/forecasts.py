"""The forecast record: results/forecasts/forecasts.jsonl (SPEC section 4.5).

Forecasts are added by hand or from a task output, resolved later, and scored against the
outcome and a recorded consensus. They are never scored on trading returns.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
from pathlib import Path

from pydantic import ValidationError

from fuzzy_eval.config import ConfigError
from fuzzy_eval.io.results import jsonl_lines, read_jsonl
from fuzzy_eval.runner.context import sha256_text
from fuzzy_eval.schemas.forecasts import Forecast
from fuzzy_eval.schemas.runs import Arm, RunRecord, RunSummary
from fuzzy_eval.schemas.tasks import Task, ToolSetting
from fuzzy_eval.validation import Loaded

# A line that opens with the word "Probability", allowing Markdown quoting and emphasis...
_OPENS = re.compile(r"[ \t>*_#-]*probability\b", re.IGNORECASE)
# ...and the one form of it that is read: "Probability: 0.35", or "35%".
_VALUE = re.compile(r"[ \t>*_#-]*probability[\s*_]*:[\s*_]*(\d*\.?\d+)(\s*%)?[\s*_.]*", re.I)
FORM = 'of the form "Probability: 0.NN"'
#: A real answer line is short. Longer ones are not parsed, so no output can stall the reader.
MAX_LINE = 100


class ForecastError(ConfigError):
    """A forecast could not be added, resolved or read."""


def forecasts_path(results_dir: Path) -> Path:
    return results_dir / "forecasts" / "forecasts.jsonl"


def load(results_dir: Path) -> list[Forecast]:
    path = forecasts_path(results_dir)
    return read_jsonl(path, Forecast) if path.is_file() else []


def extract_probability(text: str) -> float:
    """The probability a model stated on its last "Probability: ..." line.

    Only the last such line counts, and it is never guessed at: if the model restated its
    answer in another form, an earlier clean line must not be recorded in its place.
    """
    stated = [line.strip() for line in text.splitlines() if _OPENS.match(line)]
    if not stated:
        raise ForecastError(f"the output has no line {FORM}; pass --probability")
    last = stated[-1]
    match = _VALUE.fullmatch(last) if len(last) <= MAX_LINE else None
    if match is None:
        raise ForecastError(
            f'the output\'s last "Probability" line is not {FORM}; pass --probability. '
            f"The line: {last[:80]!r}"
        )
    number, percent = match.groups()
    value = float(number) / 100 if percent else float(number)
    if not 0 <= value <= 1:
        raise ForecastError(
            f"the output states a probability of {number}{'%' if percent else ''}, outside 0 to 1"
        )
    return value


def build(
    *,
    source: str,
    model_id: str,
    question: str,
    resolution_date: dt.date,
    resolution_source: str,
    probability: float,
    tools: str,
    created_at: dt.datetime,
    consensus_probability: float | None = None,
    consensus_source: str | None = None,
    consensus_as_of: dt.date | None = None,
) -> Forecast:
    """A new, unresolved forecast. A consensus comes with its source and date, or not at all."""
    consensus = (consensus_probability, consensus_source, consensus_as_of)
    if any(part is not None for part in consensus) and any(part is None for part in consensus):
        raise ForecastError(
            "a consensus needs all three of --consensus-probability, --consensus-source and "
            "--consensus-as-of"
        )
    try:
        return Forecast(
            forecast_id=f"f-{created_at:%Y%m%d}-{secrets.token_hex(3)}",
            created_at=created_at,
            source=source,
            model_id=model_id,
            question=question.strip(),
            resolution_date=resolution_date,
            resolution_source=resolution_source.strip(),
            probability=probability,
            consensus_probability=consensus_probability,
            consensus_source=consensus_source,
            consensus_as_of=consensus_as_of,
            tools=tools,
        )
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ForecastError(f"not a valid forecast: {problems}") from exc


def from_record(
    task: Task, record: RunRecord, probability: float | None = None, **consensus
) -> Forecast:
    """A forecast taken from a task's output: the question comes from its `resolves` block."""
    if task.resolves is None:
        raise ForecastError(f"task {task.label} has no `resolves` block, so it is not a forecast")
    if record.error or not record.response_text:
        raise ForecastError(f"the call for {task.label} failed, so there is no output to read")
    if probability is None:
        probability = extract_probability(record.response_text)
    return build(
        source=task.id,
        model_id=record.model_id_requested,
        question=task.resolves.question,
        resolution_date=task.resolves.date,
        resolution_source=task.resolves.source,
        probability=probability,
        tools="off" if record.tools is ToolSetting.NONE else "on",
        created_at=record.created_at,  # when the model made the forecast
        **consensus,
    )


def from_run(
    loaded: Loaded,
    summary: RunSummary,
    records: list[RunRecord],
    task_id: str,
    model_id: str,
    sample: int = 0,
    probability: float | None = None,
    **consensus,
) -> Forecast:
    """The forecast one model made on one task in a run (default arm)."""
    if summary.config.mock:
        raise ForecastError(
            f"run {summary.run_id} used the mock client, so its outputs are not forecasts"
        )
    matches = [
        record
        for record in records
        if record.task_id == task_id
        and record.model_id_requested == model_id
        and record.arm is Arm.DEFAULT
        and record.sample_index == sample
    ]
    if not matches:
        raise ForecastError(
            f"run {summary.run_id} has no output for task {task_id}, {model_id}, sample {sample}"
        )
    record = matches[0]
    tasks = {candidate.key: candidate for candidate in loaded.tasks}
    task = tasks.get((record.task_id, record.task_version))
    if task is None:
        raise ForecastError(
            f"task {task_id} v{record.task_version} is not in the task files any more"
        )
    if record.prompt_sha256 != sha256_text(task.prompt):
        raise ForecastError(
            f"the prompt of {task.label} has changed since run {summary.run_id}; a changed "
            "task needs a new version"
        )
    return from_record(task, record, probability, **consensus)


def add(results_dir: Path, forecast: Forecast) -> Forecast:
    """Append a forecast to the record. The same forecast is not recorded twice."""
    existing = load(results_dir)
    for other in existing:
        same = (other.source, other.model_id, other.question, other.created_at) == (
            forecast.source,
            forecast.model_id,
            forecast.question,
            forecast.created_at,
        )
        if same:
            raise ForecastError(f"this forecast is already in the record as {other.forecast_id}")
    taken = {other.forecast_id for other in existing}
    while forecast.forecast_id in taken:
        forecast = forecast.model_copy(
            update={"forecast_id": f"f-{forecast.created_at:%Y%m%d}-{secrets.token_hex(3)}"}
        )
    path = forecasts_path(results_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A record edited by hand may have lost its last line break; never glue two lines together.
    content = path.read_bytes() if path.is_file() else b""
    unfinished = bool(content) and not content.endswith(b"\n")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(("\n" if unfinished else "") + forecast.model_dump_json() + "\n")
    return forecast


def resolve(
    results_dir: Path,
    forecast_id: str,
    outcome: int,
    now: dt.datetime | None = None,
    *,
    force: bool = False,
) -> Forecast:
    """Record how a forecast turned out. Every other line of the record is left as it is.

    An outcome recorded before the resolution date is usually a slip, and it would be scored,
    so it is refused unless `force` is set. The date is today's, or that of `now` when given.
    """
    if outcome not in (0, 1):
        raise ForecastError("the outcome must be 0 (it did not happen) or 1 (it happened)")
    path = forecasts_path(results_dir)
    lines = jsonl_lines(path.read_text(encoding="utf-8")) if path.is_file() else []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            forecast = Forecast.model_validate_json(line)
        except ValidationError as exc:
            raise ForecastError(f"{path}: line {index + 1} is not a valid forecast") from exc
        if forecast.forecast_id != forecast_id:
            continue
        if forecast.resolved_outcome is not None:
            when = f" on {forecast.resolved_at:%Y-%m-%d}" if forecast.resolved_at else ""
            raise ForecastError(
                f"{forecast_id} was already resolved as {forecast.resolved_outcome}{when}. "
                f"To correct a mistake, edit its line in {path}"
            )
        day = today() if now is None else now.astimezone().date()
        if forecast.resolution_date > day and not force:
            raise ForecastError(
                f"{forecast_id} resolves on {forecast.resolution_date}, and today is {day}. "
                "If the outcome is already settled, pass --force to record it now"
            )
        forecast = forecast.model_copy(
            update={"resolved_outcome": outcome, "resolved_at": now or dt.datetime.now(dt.UTC)}
        )
        # Only the two fields change; anything else on the line is kept, known to us or not.
        raw = json.loads(line)
        raw.update(forecast.model_dump(mode="json", include={"resolved_outcome", "resolved_at"}))
        lines[index] = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        return forecast
    raise ForecastError(f"there is no forecast {forecast_id} in {path}")


def today() -> dt.date:
    """The local date, which is what "due" is measured against."""
    return dt.date.today()


def as_of(forecasts: list[Forecast], end: dt.datetime) -> list[Forecast]:
    """The record as it stood at `end`: later forecasts dropped, later resolutions undone."""
    earlier = []
    for forecast in forecasts:
        if forecast.created_at >= end:
            continue
        if forecast.resolved_at is not None and forecast.resolved_at >= end:
            forecast = forecast.model_copy(update={"resolved_outcome": None, "resolved_at": None})
        earlier.append(forecast)
    return earlier


def due(forecasts: list[Forecast], on: dt.date) -> list[Forecast]:
    """Unresolved forecasts whose resolution date has arrived by `on`, earliest first."""
    waiting = [f for f in forecasts if f.resolved_outcome is None and f.resolution_date <= on]
    return sorted(waiting, key=lambda forecast: forecast.resolution_date)
