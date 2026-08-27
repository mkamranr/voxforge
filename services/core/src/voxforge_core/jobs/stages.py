"""Stage-level writes, split from the job store for size.

Reached as ``store.stages`` rather than as more methods on :class:`JobStore`:
the two groups have genuinely different callers. Job-level operations belong to
whoever submits and watches work; these belong to whatever is executing it, and
almost nothing calls both.

The transaction discipline is the same -- one ``session_scope`` per call, the
state change and its event inside it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine

from voxforge_core.db.base import session_scope
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.ledger import append_event, transition_stage
from voxforge_core.jobs.records import StageRecord
from voxforge_core.jobs.rows import stage_row
from voxforge_core.jobs.state import StageState

__all__ = ["StageWriter"]


class StageWriter:
    """The stage half of the job store."""

    def __init__(self, engine: Engine) -> None:
        """Write stages in the database behind ``engine``."""
        self.engine = engine

    def begin(
        self,
        job_id: str,
        position: int,
        *,
        checkpoint_hash: str | None = None,
        items_total: int | None = None,
    ) -> StageRecord:
        """Start a stage, or skip it if its checkpoint already matches.

        The returned record's state says which happened. A caller checks it and
        either does the work or moves on -- that branch is the whole of resume.
        """
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            state = StageState(stage.state)
            done = state in {StageState.SUCCEEDED, StageState.SKIPPED}

            if (
                checkpoint_hash is not None
                and done
                and (stage.checkpoint_hash == checkpoint_hash)
            ):
                # Same inputs, already run. Returning without touching anything
                # keeps the timeline honest: a second resume should not look
                # like a second run.
                return StageRecord.of(stage)

            if state is not StageState.PENDING:
                # Reopening. Legal for every terminal stage state -- see the
                # note on the stage transition table -- because a stage is only
                # terminal within one attempt.
                transition_stage(session, stage, StageState.PENDING)
                if done:
                    # Its work is being redone from scratch, so the item
                    # counter starts again. An interrupted stage is the
                    # opposite case and keeps its count: that partial work is
                    # exactly what the counter exists to preserve.
                    stage.items_done = 0

            if items_total is not None:
                stage.items_total = items_total
            if checkpoint_hash is not None:
                stage.checkpoint_hash = checkpoint_hash

            transition_stage(
                session,
                stage,
                StageState.RUNNING,
                event=JobEventType.STAGE_STARTED,
                payload={
                    "position": position,
                    "name": stage.name,
                    "items_total": stage.items_total,
                    "resumed_from": stage.items_done or None,
                },
            )
            return StageRecord.of(stage)

    def declare_items(self, job_id: str, position: int, total: int) -> None:
        """Record how many items this stage will process.

        Separate from ``begin`` because the count is usually not known when the
        stage starts: how many sentences a narration has is decided by the
        *previous* stage, and a job's stage list is written when it is
        submitted. Without this the progress bar for the longest stage in the
        system would have no denominator.
        """
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            stage.items_total = total
            # Clamp rather than let the check constraint reject the write: a
            # resumed stage can already have counted past a total that has
            # since shrunk, and failing the job over that would be absurd.
            stage.items_done = min(stage.items_done, total)
            append_event(
                session,
                job_id,
                JobEventType.STAGE_PROGRESS,
                {
                    "position": position,
                    "name": stage.name,
                    "items_done": stage.items_done,
                    "items_total": total,
                },
            )

    def skip(self, job_id: str, position: int, reason: str) -> StageRecord:
        """Mark a stage skipped without running it."""
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            transition_stage(
                session,
                stage,
                StageState.SKIPPED,
                event=JobEventType.STAGE_SKIPPED,
                payload={"position": position, "name": stage.name, "reason": reason},
            )
            return StageRecord.of(stage)

    def progress(
        self, job_id: str, position: int, items_done: int, message: str | None = None
    ) -> None:
        """Record within-stage progress. This is the per-item checkpoint.

        Committed, not buffered. The point of counting items is that a kill
        between two of them costs one item, and a counter held in memory until
        the stage ends would cost the whole stage.
        """
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            total = stage.items_total
            stage.items_done = items_done if total is None else min(items_done, total)
            append_event(
                session,
                job_id,
                JobEventType.STAGE_PROGRESS,
                {
                    "position": position,
                    "name": stage.name,
                    "items_done": stage.items_done,
                    "items_total": total,
                    "message": message,
                },
            )

    def complete(
        self, job_id: str, position: int, output: dict[str, Any] | None = None
    ) -> None:
        """Finish a stage, writing its output in the same transaction."""
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            if stage.items_total is not None:
                stage.items_done = stage.items_total
            transition_stage(
                session,
                stage,
                StageState.SUCCEEDED,
                output=output or {},
                event=JobEventType.STAGE_SUCCEEDED,
                payload={"position": position, "name": stage.name},
            )

    def fail(self, job_id: str, position: int, error: str) -> None:
        """Mark a stage failed. The job is failed separately, by its runner."""
        with session_scope(self.engine) as session:
            stage = stage_row(session, job_id, position)
            transition_stage(
                session,
                stage,
                StageState.FAILED,
                error=error,
                event=JobEventType.STAGE_FAILED,
                payload={"position": position, "name": stage.name, "error": error},
            )
