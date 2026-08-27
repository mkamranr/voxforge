"""Wire shapes for the job API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

__all__ = ["JobCreate", "JobEventRead", "JobRead", "StageRead"]


class JobCreate(BaseModel):
    """Submit a job."""

    kind: str = Field(description="synthesize or transcribe")
    #: The kind's own request shape. Deliberately untyped here: validation
    #: belongs to the job definition, which knows what its stages need, and a
    #: schema per kind in this file would be a second place to keep in step.
    request: dict[str, Any] = Field(default_factory=dict)


class StageRead(BaseModel):
    """One stage of a job."""

    position: int
    name: str
    state: str
    items_total: int | None
    items_done: int
    fraction: float
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None


class JobRead(BaseModel):
    """A job and, when asked for one specifically, its stages."""

    id: str
    kind: str
    state: str
    progress: float
    attempts: int
    error: str | None
    result: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    stages: list[StageRead] = Field(default_factory=list)


class JobEventRead(BaseModel):
    """One entry from a job's event log."""

    seq: int
    type: str
    payload: dict[str, Any]
    created_at: datetime
