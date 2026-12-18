"""Grades and the blind-grading key (SPEC section 4.4)."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import Field

from fuzzy_eval.schemas.base import Record, Strict
from fuzzy_eval.schemas.runs import ModelRef


class Choice(StrEnum):
    A = "A"
    B = "B"
    TIE = "tie"


class GradeItem(Strict):
    pair_id: str
    task_id: str
    choice: Choice
    reason: str = ""
    seconds_spent: float = Field(ge=0)


class Grades(Strict):
    """results/grades/<grading_id>.json, as downloaded from the grading page."""

    grading_id: str
    created_at: dt.datetime
    #: A person's name, or a judge model's ID.
    grader: str = Field(min_length=1)
    items: list[GradeItem]


class KeyItem(Record):
    pair_id: str
    task_id: str
    task_version: int
    capability: str
    sample_index: int
    #: The model ID behind each label on the page.
    a: str
    b: str


class GradingKey(Record):
    """results/grading/<grading_id>/key.json: which model is A and which is B.

    Written when the page is built. It is never part of the page.
    """

    grading_id: str
    created_at: dt.datetime
    run_id: str
    #: `--compare <baseline> <candidate>`: scores are the candidate's win rate over the baseline.
    baseline: ModelRef
    candidate: ModelRef
    seed: int
    items: list[KeyItem]
