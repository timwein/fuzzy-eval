"""Task schema (SPEC section 4.1)."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from fuzzy_eval.schemas.base import Strict


class Module(StrEnum):
    BATTERY = "battery"
    REPLAY = "replay"
    PUSHBACK = "pushback"
    EVENTS = "events"
    FORECASTS = "forecasts"
    ADVERSARIAL = "adversarial"
    EXPLANATION_ROUND = "explanation_round"
    SLACK = "slack"
    BACKTEST = "backtest"


#: Modules the harness can load, validate and run. The others arrive in later phases.
BUILT_MODULES = frozenset({Module.BATTERY})


class Capability(StrEnum):
    EXPLANATION = "explanation"
    EPISTEMICS = "epistemics"
    HYPOTHESIS_GENERATION = "hypothesis_generation"
    RESEARCH_TASTE = "research_taste"
    ORGANIZATIONAL_READ = "organizational_read"
    MULTI_ORDER_REASONING = "multi_order_reasoning"
    MARKET_MACRO_JUDGMENT = "market_macro_judgment"
    SELF_VERIFICATION = "self_verification"


class Privacy(StrEnum):
    PRIVATE = "private"
    PUBLIC = "public"


class ToolSetting(StrEnum):
    NONE = "none"
    SEARCH = "search"
    SEARCH_CODE = "search_code"


class GradingMethod(StrEnum):
    SIDE_BY_SIDE = "side_by_side"
    ANSWER_KEY_JUDGE = "answer_key_judge"
    BRIER = "brier"
    CONSENSUS_SKILL = "consensus_skill"
    EVENT_OVERLAP = "event_overlap"
    RANK_CORR = "rank_corr"
    SLACK = "slack"
    HUMAN_QUIZ = "human_quiz"


#: Methods that score a forecast against its outcome. Such a task must say what it resolves on.
FORECAST_METHODS = frozenset({GradingMethod.BRIER, GradingMethod.CONSENSUS_SKILL})


class TaskStatus(StrEnum):
    READY = "ready"
    NEEDS_INPUTS = "needs_inputs"
    NEEDS_REVIEW = "needs_review"
    NEEDS_WRITING = "needs_writing"
    RETIRED = "retired"


class Grading(Strict):
    method: GradingMethod
    #: What a strong answer does. Shown to the human grader after they pick, never to the model.
    notes: str = ""
    answer_key: Any = None


class Resolves(Strict):
    date: dt.date
    question: str = Field(min_length=1)
    source: str = Field(min_length=1)


class Task(Strict):
    id: str = Field(min_length=1)
    version: int = Field(ge=1)
    module: Module
    capability: Capability
    privacy: Privacy
    as_of: dt.date
    tools: ToolSetting = ToolSetting.NONE
    inputs: tuple[str, ...] = ()
    prompt: str = Field(min_length=1)
    grading: Grading
    resolves: Resolves | None = None
    phase1: bool = False
    status: TaskStatus

    @model_validator(mode="after")
    def _answer_key_when_the_method_needs_it(self) -> Task:
        needs_key = (
            self.grading.method is GradingMethod.ANSWER_KEY_JUDGE or self.module is Module.REPLAY
        )
        if needs_key and self.grading.answer_key in (None, "", [], {}):
            raise ValueError("grading.answer_key is required for answer_key_judge and replay tasks")
        return self

    @model_validator(mode="after")
    def _resolves_when_the_method_scores_a_forecast(self) -> Task:
        if self.grading.method in FORECAST_METHODS and self.resolves is None:
            raise ValueError(
                "resolves is required for brier and consensus_skill tasks: "
                "a forecast needs a date, a question and a source"
            )
        return self

    @property
    def key(self) -> tuple[str, int]:
        return (self.id, self.version)

    @property
    def label(self) -> str:
        return f"{self.id} v{self.version}"
