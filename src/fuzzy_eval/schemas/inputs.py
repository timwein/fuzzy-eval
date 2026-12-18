"""Input manifest schema (SPEC section 4.2)."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import Field

from fuzzy_eval.schemas.base import Strict


class InputKind(StrEnum):
    DOCUMENT = "document"
    TRANSCRIPT = "transcript"
    THREAD = "thread"
    DATASET = "dataset"


class InputStatus(StrEnum):
    TO_EXPORT = "to_export"
    EXPORTED = "exported"  # file present, not yet hashed
    READY = "ready"


class InputEntry(Strict):
    id: str = Field(min_length=1)
    kind: InputKind
    source: str | None = None
    #: Relative to the data repo root, and inside its inputs/ directory.
    path: str = Field(min_length=1)
    snapshot_date: dt.date | None = None
    #: Filled by `fe snapshot add`.
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: InputStatus
    notes: str | None = None
