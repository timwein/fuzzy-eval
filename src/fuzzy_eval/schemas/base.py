"""Base classes for the harness's data models."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    """For files a person writes: an unknown field is a mistake, so it is an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Record(BaseModel):
    """For results the harness writes: later versions may add fields, so extras are ignored."""

    model_config = ConfigDict(extra="ignore")
