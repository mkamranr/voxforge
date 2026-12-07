"""The job store: one transaction per state change, events written with them.

Every method here opens a ``session_scope`` and closes it before returning, so
a caller never holds a session and never has to think about one. The writes
themselves live in :mod:`voxforge_core.jobs.ledger`; this is the transaction
boundary and the conversion to plain records. Stage-level writes are on
``store.stages`` -- see :mod:`voxforge_core.jobs.stages`.

See docs/decisions/ADR-016-job-store.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import CursorResult, Engine, Float, case, cast, func, select, update
from sqlalchemy.orm import Session

from voxforge_core.db.base import session_scope
from voxforge_core.db.jobs import Job, JobEvent, JobStage
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.ledger import (
    append_event,
    dumps,
    transition_job,
    transition_stage,
)
from voxforge_core.jobs.records import EventRecord, JobRecord, StageSpec
from voxforge_core.jobs.rows import UnknownJob, UnknownStage, job_row, stage_rows
from voxforge_core.jobs.stages import StageWriter
from voxforge_core.jobs.state import JobState, StageState

__all__ = ["JobStore", "UnknownJob", "UnknownStage"]


def _progress_for(session: Session, job_ids: list[str]) -> dict[str, float]:
    """How far along each job is, in one query rather than N.

    Loading every stage of every listed job is what ``list_jobs`` avoids; this
    gets the same number from an aggregate. A skipped stage counts as done --
    resumed work is finished work as far as a progress bar is concerned.
    """
    if not job_ids:
        return {}

    fraction = case(
        (
            JobStage.state.in_([StageState.SUCCEEDED.value, StageState.SKIPPED.value]),
            1.0,
        ),
        (
            JobStage.items_total > 0,
            func.min(1.0, cast(JobStage.items_done, Float) / JobStage.items_total),
        ),
        else_=0.0,
    )
    rows = session.execute(
        select(JobStage.job_id, func.avg(fraction))
        .where(JobStage.job_id.in_(job_ids))
        .group_by(JobStage.job_id)
    )
    return {str(job_id): float(value or 0.0) for job_id, value in rows}


class JobStore:
    """Durable job state, readable by the API while the worker writes it."""

    def __init__(self, engine: Engine) -> None:
        """Store jobs in the database behind ``engine``."""
        self.engine = engine
        #: Stage-level writes. Split out because the callers differ: this half
        #: is used by whatever executes a job, the rest by whatever submits it.
        self.stages = StageWriter(engine)

    # -- creating and reading -------------------------------------------------

    def create(
        self,
        kind: str,
        request: dict[str, Any],
        stages: Sequence[StageSpec],
    ) -> str:
        """Queue a job with its stages already laid out.

        Stages are written up front rather than as they start, so the interface
        can show the whole plan from the moment the job is submitted -- "step 2
        of 5" needs to know there are five.
        """
        if not stages:
            raise ValueError("a job needs at least one stage")

        with session_scope(self.engine) as session:
            job = Job(kind=kind, request_json=dumps(request))
            session.add(job)
            session.flush()
            for position, spec in enumerate(stages):
                session.add(
                    JobStage(
                        job_id=job.id,
                        position=position,
                        name=spec.name,
                        items_total=spec.items_total,
                    )
                )
            append_event(
                session,
                job.id,
                JobEventType.CREATED,
                {"kind": kind, "stages": [spec.name for spec in stages]},
            )
            return job.id

    def get(self, job_id: str) -> JobRecord | None:
        """One job with its stages, or None."""
        with session_scope(self.engine) as session:
            row = session.get(Job, job_id)
            if row is None:
                return None
            return JobRecord.of(row, stage_rows(session, job_id))

    def list_jobs(
        self, *, states: Sequence[JobState] | None = None, limit: int = 50
    ) -> list[JobRecord]:
        """Most recent jobs first, without their stages.

        Stages are omitted here on purpose: a list of fifty jobs would
        otherwise be fifty extra queries to render a column nobody reads until
        they open one.
        """
        statement = select(Job).order_by(Job.created_at.desc()).limit(min(limit, 200))
        if states:
            statement = statement.where(Job.state.in_([s.value for s in states]))
        with session_scope(self.engine) as session:
            rows = list(session.scalars(statement))
            progress = _progress_for(session, [row.id for row in rows])
            return [
                JobRecord.of(row, summary_progress=progress.get(row.id)) for row in rows
            ]

    def events_after(
        self, job_id: str, after_seq: int = -1, limit: int = 500
    ) -> list[EventRecord]:
        """Events with a sequence number strictly greater than ``after_seq``.

        ``-1`` is the default rather than ``0`` because sequence numbers start
        at zero, and "everything" has to be expressible. A client that has seen
        nothing sends -1; one that has seen event 0 sends 0 and does not get it
        again. This is the off-by-one the whole replay mechanism turns on, so
        it is spelled out here and asserted in the tests.
        """
        with session_scope(self.engine) as session:
            rows = session.scalars(
                select(JobEvent)
                .where(JobEvent.job_id == job_id, JobEvent.seq > after_seq)
                .order_by(JobEvent.seq)
                .limit(limit)
            )
            return [EventRecord.of(row) for row in rows]

    # -- the worker's side ----------------------------------------------------

    def claim_next(self, worker_pid: int) -> JobRecord | None:
        """Take the oldest queued job, or None if there is none.

        FIFO, one at a time. Priorities and concurrency are M11's problem and
        inventing them here would be inventing them without a workload.

        The claim is a compare-and-set. Between reading which job is oldest
        and taking it, someone else can cancel it: since M7 every edit cancels
        the queued export it supersedes. A plain read-then-write would then
        write ``running`` over a cancelled row. The conditional update takes
        SQLite's write lock and only succeeds if the job is still queued;
        if it is not, the next one is tried.
        """
        while True:
            candidate = self._oldest_queued()
            if candidate is None:
                return None
            with session_scope(self.engine) as session:
                taken: CursorResult[Any] = session.execute(  # type: ignore[assignment]
                    update(Job)
                    .where(Job.id == candidate, Job.state == JobState.QUEUED.value)
                    .values(worker_pid=worker_pid)
                    .execution_options(synchronize_session=False)
                )
                if taken.rowcount != 1:
                    continue  # cancelled or claimed since it was read
                # Read under the write lock just taken, so it is current.
                row = session.get(Job, candidate, populate_existing=True)
                if row is None:  # pragma: no cover - the update just matched it
                    continue
                row.attempts += 1
                transition_job(
                    session,
                    row,
                    JobState.RUNNING,
                    event=JobEventType.STARTED,
                    payload={"worker_pid": worker_pid, "attempt": row.attempts},
                )
                return JobRecord.of(row, stage_rows(session, row.id))

    def _oldest_queued(self) -> str | None:
        with session_scope(self.engine) as session:
            return session.scalars(
                select(Job.id)
                .where(Job.state == JobState.QUEUED.value)
                .order_by(Job.created_at)
                .limit(1)
            ).first()

    # -- finishing ------------------------------------------------------------

    def succeed(self, job_id: str, result: dict[str, Any] | None = None) -> None:
        """Mark a job succeeded and store its result."""
        with session_scope(self.engine) as session:
            job = job_row(session, job_id)
            job.result_json = dumps(result)
            transition_job(
                session, job, JobState.SUCCEEDED, event=JobEventType.SUCCEEDED
            )

    def fail(self, job_id: str, error: str) -> None:
        """Mark a job failed with a message."""
        with session_scope(self.engine) as session:
            job = job_row(session, job_id)
            job.error = error
            transition_job(
                session,
                job,
                JobState.FAILED,
                event=JobEventType.FAILED,
                payload={"error": error},
            )

    def request_cancel(self, job_id: str) -> JobState:
        """Ask for a job to stop, and return the state it is now in.

        A queued job is cancelled outright -- nothing has started, so there is
        nothing to ask. A running one goes to CANCELLING and stays there until
        the worker confirms the engine is dead. A job already finished is left
        exactly as it is: cancelling something that has ended is not an error,
        it is just late.
        """
        with session_scope(self.engine) as session:
            job = job_row(session, job_id)
            current = JobState(job.state)

            if current in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}:
                return current
            if current is JobState.CANCELLING:
                return current

            target = (
                JobState.CANCELLED
                if current is JobState.QUEUED
                else JobState.CANCELLING
            )
            event = (
                JobEventType.CANCELLED
                if target is JobState.CANCELLED
                else JobEventType.CANCELLING
            )
            transition_job(session, job, target, event=event)
            return target

    def confirm_cancelled(self, job_id: str) -> None:
        """The worker has stopped and every subprocess is gone."""
        with session_scope(self.engine) as session:
            job = job_row(session, job_id)
            for stage in stage_rows(session, job_id):
                if StageState(stage.state) is StageState.RUNNING:
                    transition_stage(session, stage, StageState.CANCELLED)
            transition_job(
                session, job, JobState.CANCELLED, event=JobEventType.CANCELLED
            )

    def cancel_requested(self, job_id: str) -> bool:
        """Whether the worker should stop. Polled between items."""
        with session_scope(self.engine) as session:
            job = session.get(Job, job_id)
            return job is not None and job.cancel_requested_at is not None

    def log(self, job_id: str, message: str, level: str = "info") -> None:
        """Append a free-text line to the job's timeline."""
        with session_scope(self.engine) as session:
            append_event(
                session,
                job_id,
                JobEventType.LOG,
                {"level": level, "message": message},
            )
