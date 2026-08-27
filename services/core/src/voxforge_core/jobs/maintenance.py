"""Startup housekeeping: recovering abandoned jobs and pruning the event log.

Both run when the backend starts, and pruning also runs daily. Neither belongs
in the hot path -- a retention sweep on every event append would make the
cheapest write in the system the most expensive one.

See docs/decisions/ADR-016-job-store.md.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, Engine, delete, select

from voxforge_core.db.base import session_scope
from voxforge_core.db.jobs import Job, JobEvent
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.ledger import append_event, transition_job
from voxforge_core.jobs.rows import stage_rows
from voxforge_core.jobs.state import JobState, StageState, is_terminal

__all__ = ["MAX_ATTEMPTS", "RETENTION_DAYS", "prune_events", "recover_abandoned"]

#: How long a terminal job's events survive. Seven days because the events are
#: small and their value is diagnostic -- "why did last Tuesday's dub fail" is
#: a real question, and a log already tidied away cannot answer it.
RETENTION_DAYS = 7

#: How many times a job may be claimed before recovery gives up on it. Three,
#: so a transient crash is survived twice and a deterministic one stops.
#: Without a bound, a job whose work reliably kills the worker would be
#: recovered and reclaimed forever, and the symptom would be a restart loop
#: with no failed job to point at.
MAX_ATTEMPTS = 3


def _utcnow() -> datetime:
    return datetime.now(UTC)


def recover_abandoned(engine: Engine, *, is_alive: Callable[[int], bool]) -> list[str]:
    """Requeue jobs whose worker is gone. Returns the job ids touched.

    A job in RUNNING whose worker process no longer exists was interrupted --
    by a crash, a ``kill -9``, or the machine going away. Its running stage is
    put back to PENDING and the job to QUEUED, so the next worker resumes from
    the last stage that actually finished.

    A job in CANCELLING is finished as CANCELLED instead. The user asked for it
    to stop and it stopped; requeueing would restart work that was explicitly
    cancelled, which is a worse outcome than the crash was.

    Discarding the interrupted stage is safe *because* of the write-then-mark
    invariant in ADR-016: a stage is only SUCCEEDED once its output is durable,
    so a stage that is not SUCCEEDED has no output anyone has depended on. Its
    item counter survives, which is what makes this resume rather than restart.

    ``is_alive`` is injected rather than calling ``os.kill`` directly: PIDs are
    reused, and deciding whether a given PID is *our* worker is the caller's
    business, not this function's.
    """
    recovered: list[str] = []
    live_states = (JobState.RUNNING.value, JobState.CANCELLING.value)

    with session_scope(engine) as session:
        rows = list(session.scalars(select(Job).where(Job.state.in_(live_states))))
        for job in rows:
            if job.worker_pid is not None and is_alive(job.worker_pid):
                continue

            was_cancelling = JobState(job.state) is JobState.CANCELLING

            for stage in stage_rows(session, job.id):
                state = StageState(stage.state)
                if state is StageState.RUNNING:
                    stage.state = (
                        StageState.CANCELLED.value
                        if was_cancelling
                        else StageState.PENDING.value
                    )
                    stage.started_at = None
                    stage.finished_at = None

            job.worker_pid = None
            recovered.append(job.id)

            if was_cancelling:
                # The user asked for this to stop and it stopped -- violently,
                # but it stopped, and the worker holding its engine is gone.
                # Requeueing here would restart work that was explicitly
                # cancelled, which is worse than a crash.
                transition_job(
                    session,
                    job,
                    JobState.CANCELLED,
                    event=JobEventType.CANCELLED,
                    payload={"reason": "worker exited during cancellation"},
                )
                continue

            if job.attempts >= MAX_ATTEMPTS:
                job.error = (
                    f"abandoned by its worker {job.attempts} times; not retried again"
                )
                transition_job(
                    session,
                    job,
                    JobState.FAILED,
                    event=JobEventType.FAILED,
                    payload={"error": job.error, "attempts": job.attempts},
                )
                continue

            append_event(
                session,
                job.id,
                JobEventType.RECOVERED,
                {"attempts": job.attempts, "was": job.state},
            )
            transition_job(session, job, JobState.QUEUED)

    return recovered


def prune_events(
    engine: Engine,
    *,
    retention_days: int = RETENTION_DAYS,
    now: datetime | None = None,
) -> int:
    """Delete events for jobs that finished more than ``retention_days`` ago.

    Events for a live job are never pruned, whatever their age: a long job is
    not a stale one, and losing the start of its timeline would be worse than
    keeping it.

    ``now`` is injectable so the test does not have to wait a week.
    """
    cutoff = (now or _utcnow()) - timedelta(days=retention_days)
    terminal = [state.value for state in JobState if is_terminal(state)]

    with session_scope(engine) as session:
        stale = session.scalars(
            select(Job.id).where(
                Job.state.in_(terminal),
                Job.finished_at.is_not(None),
                Job.finished_at < cutoff,
            )
        ).all()
        if not stale:
            return 0
        # CursorResult, not the base Result that execute() is annotated to
        # return -- a DELETE always produces one, but the overload cannot say
        # so, and rowcount is the only way to report how much was pruned.
        result = cast(
            "CursorResult[Any]",
            session.execute(delete(JobEvent).where(JobEvent.job_id.in_(list(stale)))),
        )
        return int(result.rowcount or 0)
