"""Reading a downloaded grades file back in and mapping choices to models through the key."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from fuzzy_eval.grading.pairs import GradingError, check_grader
from fuzzy_eval.io.results import SAFE_ID, read_json, write_json
from fuzzy_eval.schemas.grades import Choice, GradeItem, Grades, GradingKey, KeyItem


class Winner(StrEnum):
    BASELINE = "baseline"
    CANDIDATE = "candidate"
    TIE = "tie"


@dataclass(frozen=True)
class Judged:
    """One graded pair, with the label the grader picked turned back into a model."""

    item: KeyItem
    grade: GradeItem
    winner: Winner


def key_path(results_dir: Path, grading_id: str) -> Path:
    return results_dir / "grading" / grading_id / "key.json"


def grades_path(results_dir: Path, grading_id: str) -> Path:
    return results_dir / "grades" / f"{grading_id}.json"


def load_key(results_dir: Path, grading_id: str) -> GradingKey:
    if not SAFE_ID.fullmatch(grading_id):
        raise GradingError(f"{grading_id!r} is not a grading ID")
    path = key_path(results_dir, grading_id)
    if not path.is_file():
        raise GradingError(f"unknown grading ID {grading_id}: there is no key at {path}")
    return read_json(path, GradingKey)


def judge(grades: Grades, key: GradingKey) -> list[Judged]:
    """Check a grades file against its key and say which model each choice was for."""
    if grades.grading_id != key.grading_id:
        raise GradingError("the grades and the key are for different gradings")
    check_grader(grades.grader, key.baseline, key.candidate)
    by_pair = {item.pair_id: item for item in key.items}
    seen: set[str] = set()
    judged = []
    for grade in grades.items:
        item = by_pair.get(grade.pair_id)
        if item is None:
            raise GradingError(f"pair {grade.pair_id} is not part of grading {key.grading_id}")
        if grade.pair_id in seen:
            raise GradingError(f"pair {grade.pair_id} is graded more than once")
        seen.add(grade.pair_id)
        if grade.task_id != item.task_id:
            raise GradingError(
                f"pair {grade.pair_id} is task {item.task_id} in the key but "
                f"{grade.task_id} in the grades file"
            )
        if grade.choice is Choice.TIE:
            winner = Winner.TIE
        else:
            chosen = item.a if grade.choice is Choice.A else item.b
            winner = Winner.CANDIDATE if chosen == key.candidate.id else Winner.BASELINE
        judged.append(Judged(item, grade, winner))
    return judged


@dataclass(frozen=True)
class Ingested:
    grades: Grades
    key: GradingKey
    judged: list[Judged]
    path: Path
    #: False when an identical file was already stored.
    changed: bool


def ingest(results_dir: Path, file: Path, replace: bool = False) -> Ingested:
    """Validate a grades file and store it at results/grades/<grading_id>.json."""
    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise GradingError(f"cannot read {file}: {exc}") from exc
    except ValueError as exc:
        raise GradingError(f"{file} is not JSON: {exc}") from exc
    try:
        grades = Grades.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise GradingError(f"{file} is not a valid grades file: {problems}") from exc
    key = load_key(results_dir, grades.grading_id)
    judged = judge(grades, key)

    path = grades_path(results_dir, grades.grading_id)
    if path.is_file():
        if read_json(path, Grades) == grades:
            return Ingested(grades, key, judged, path, changed=False)
        if not replace:
            raise GradingError(
                f"grades for {grades.grading_id} are already stored and differ from this file; "
                "pass --replace to overwrite them"
            )
    write_json(path, grades)
    return Ingested(grades, key, judged, path, changed=True)
