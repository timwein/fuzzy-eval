"""Forecast record schema (SPEC section 4.5)."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import AwareDatetime, Field

from fuzzy_eval.schemas.base import Record


class Forecast(Record):
    """One line of results/forecasts/forecasts.jsonl."""

    forecast_id: str
    #: When the forecast was made.
    created_at: AwareDatetime
    #: A task ID, or "chat" for a forecast entered by hand.
    source: str
    model_id: str
    question: str = Field(min_length=1)
    resolution_date: dt.date
    resolution_source: str = Field(min_length=1)
    probability: float = Field(ge=0, le=1)
    consensus_probability: float | None = Field(default=None, ge=0, le=1)
    consensus_source: str | None = None
    consensus_as_of: dt.date | None = None
    tools: Literal["on", "off"]
    resolved_outcome: Literal[0, 1] | None = None
    resolved_at: AwareDatetime | None = None
