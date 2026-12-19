"""Run record and run summary schemas (SPEC section 4.3)."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Any, Literal

from fuzzy_eval.schemas.base import Record
from fuzzy_eval.schemas.tasks import ToolSetting


class Arm(StrEnum):
    DEFAULT = "default"
    UNPROMPTED = "unprompted"
    PROMPTED = "prompted"
    PUSHBACK_VALID = "pushback_valid"
    PUSHBACK_INVALID = "pushback_invalid"
    PUSHBACK_EMPTY = "pushback_empty"
    TOOLS_ON = "tools_on"
    TOOLS_OFF = "tools_off"


class Usage(Record):
    """Token counts as billed. `input` excludes tokens read from or written to the cache."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    web_searches: int = 0

    @property
    def prompt_tokens(self) -> int:
        return self.input + self.cache_read + self.cache_write

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input=self.input + other.input,
            output=self.output + other.output,
            cache_read=self.cache_read + other.cache_read,
            cache_write=self.cache_write + other.cache_write,
            web_searches=self.web_searches + other.web_searches,
        )


class RunParams(Record):
    max_tokens: int
    #: Never sent: the current models reject sampling parameters. Kept so the record says so.
    temperature: float | None = None
    effort_or_thinking: dict[str, str]


class ToolCall(Record):
    type: str
    name: str
    input: dict[str, Any] | None = None


class RunRecord(Record):
    """One line of records.jsonl: one model call."""

    run_id: str
    created_at: dt.datetime
    harness_git_sha: str
    task_id: str
    task_version: int
    module: str
    capability: str
    arm: Arm
    model_id_requested: str
    model_id_returned: str | None
    params: RunParams
    tools: ToolSetting
    system_prompt_id: str
    prompt_sha256: str
    inputs_sha256: str
    sample_index: int
    #: SHA-256 of the full request. The request is stored at requests/<hash>.json.
    messages_sent_sha256: str
    response_text: str | None
    tool_calls: list[ToolCall]
    stop_reason: str | None
    usage: Usage
    #: True when `usage` and `cost_usd` include an estimate: the input tokens of a request
    #: that failed, which reports no usage of its own.
    usage_estimated: bool = False
    cost_usd: float
    latency_s: float
    error: str | None


class ModelRef(Record):
    name: str
    id: str


class CallRef(Record):
    task_id: str
    task_version: int
    model_id: str
    arm: Arm
    sample_index: int


class SkippedTask(Record):
    task_id: str
    task_version: int
    reasons: list[str]


class RunConfig(Record):
    suite: str
    models: list[ModelRef]
    arms: list[Arm]
    #: The run's tool setting when one was given; otherwise each task's own setting applies.
    tools: ToolSetting | None
    #: Samples per task per model when given; otherwise the default for the grading method.
    n: int | None
    system_prompt_id: str
    max_tokens: int
    effort: str
    max_run_usd: float
    estimated_usd: float | None = None
    #: The estimate if every call used all of max_tokens and the cache never helped. A real
    #: run starts only when this is within max_run_usd.
    worst_case_usd: float | None = None
    mock: bool = False


class RunTotals(Record):
    calls_planned: int = 0
    calls_made: int = 0
    errors: int = 0
    model_id_mismatches: int = 0
    usage: Usage = Usage()
    cost_usd: float = 0.0


RunStatus = Literal["running", "completed", "stopped_at_cap", "aborted", "interrupted"]


class RunSummary(Record):
    """run.json: the run's configuration and totals."""

    run_id: str
    created_at: dt.datetime
    finished_at: dt.datetime | None = None
    harness_git_sha: str
    status: RunStatus = "running"
    note: str | None = None
    config: RunConfig
    tasks: list[str] = []
    skipped: list[SkippedTask] = []
    totals: RunTotals = RunTotals()
    #: Planned calls that were never sent (cost cap reached, or the run was cut short).
    not_run: list[CallRef] = []
