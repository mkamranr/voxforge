"""Plain snapshots of job rows.

The store hands these out rather than ORM instances. A detached ORM object
looks like it still works right up until something touches a relationship it
did not eagerly load, and then it raises from wherever that happened to be --
usually a router, well away from the session that would explain it. A frozen
dataclass cannot develop that problem.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from voxforge_core.db.jobs import Job, JobEvent, JobStage
from voxforge_core.jobs.state import JobState, StageState

__all__ = ["EventRecord", "JobRecord", "StageRecord", "StageSpec"]


def _loads(raw: str | None) -> dict[str, Any]:
    """Parse a JSON column, tolerating rubbish.

    A malformed payload in the event log must not stop a job list rendering.
    The column is written by this codebase, so this should never fire -- but
    "should never" and "cannot" are different, and one of them takes the whole
    screen down.
    """
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


@dataclass(frozen=True, slots=True)
class StageSpec:
    """A stage as declared by a job definition, before it exists in the table."""

    name: str
    #: Only for stages that loop. Often unknown until an earlier stage has run,
    #: in which case the store learns it when the stage starts.
    items_total: int | None = None


@dataclass(frozen=True, slots=True)
class StageRecord:
    """One stage, as stored."""

    id: str
    position: int
    name: str
    state: StageState
    checkpoint_hash: str | None
    output: dict[str, Any]
    items_total: int | None
    items_done: int
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None

    @classmethod
    def of(cls, row: JobStage) -> StageRecord:
        """Snapshot a stage row."""
        return cls(
            id=row.id,
            position=row.position,
            name=row.name,
            state=StageState(row.state),
            checkpoint_hash=row.checkpoint_hash,
            output=_loads(row.output_json),
            items_total=row.items_total,
            items_done=row.items_done,
            started_at=row.started_at,
            finished_at=row.finished_at,
            error=row.error,
        )

    @property
    def fraction(self) -> float:
        """How far through this stage is, between 0 and 1.

        A stage that does not loop reports 0 or 1 rather than pretending to
        know more. Guessing an intermediate number would make a progress bar
        move smoothly and mean nothing.
        """
        if self.state in {StageState.SUCCEEDED, StageState.SKIPPED}:
            return 1.0
        if not self.items_total:
            return 0.0
        return min(1.0, self.items_done / self.items_total)


@dataclass(frozen=True, slots=True)
class JobRecord:
    """One job and its stages."""

    id: str
    kind: str
    state: JobState
    request: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    worker_pid: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancel_requested_at: datetime | None
    stages: tuple[StageRecord, ...] = field(default_factory=tuple)
    #: Set by ``list_jobs``, which computes it in one aggregate query rather
    #: than loading every stage of every job. Without it a listed job reports
    #: 0% however far along it is, because ``progress`` has no stages to look
    #: at -- a wrong number, which is worse than no number.
    summary_progress: float | None = None

    @classmethod
    def of(
        cls,
        row: Job,
        stages: list[JobStage] | None = None,
        *,
        summary_progress: float | None = None,
    ) -> JobRecord:
        """Snapshot a job row and the stages passed with it.

        Stages are supplied rather than read off the relationship, so a caller
        that does not need them does not pay for the query.
        """
        return cls(
            id=row.id,
            kind=row.kind,
            state=JobState(row.state),
            request=_loads(row.request_json),
            result=_loads(row.result_json) if row.result_json else None,
            error=row.error,
            attempts=row.attempts,
            worker_pid=row.worker_pid,
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
            cancel_requested_at=row.cancel_requested_at,
            stages=tuple(StageRecord.of(stage) for stage in (stages or [])),
            summary_progress=summary_progress,
        )

    @property
    def progress(self) -> float:
        """Overall completion, between 0 and 1.

        Stages are weighted equally. That is wrong -- a transcribe stage is not
        the cost of a load-model stage -- but it is wrong in a way the user can
        predict, whereas weights guessed at design time are wrong in a way that
        makes the bar jump backwards. Real weights need measurements this
        milestone does not have.
        """
        if self.stages:
            return sum(stage.fraction for stage in self.stages) / len(self.stages)
        if self.summary_progress is not None:
            return self.summary_progress
        # Neither loaded: the only honest answers are the two certain ones.
        return 1.0 if self.state is JobState.SUCCEEDED else 0.0


@dataclass(frozen=True, slots=True)
class EventRecord:
    """One entry from the event log."""

    seq: int
    type: str
    payload: dict[str, Any]
    created_at: datetime

    @classmethod
    def of(cls, row: JobEvent) -> EventRecord:
        """Snapshot an event row."""
        return cls(
            seq=row.seq,
            type=row.type,
            payload=_loads(row.payload_json),
            created_at=row.created_at,
        )
