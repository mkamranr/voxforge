"""The writes that keep a job's state and its event log consistent.

Free functions over an open session rather than methods on the store, so the
transaction boundary is somewhere else and these can be composed: several of
them in one ``session_scope`` is the normal case, and it is the reason a state
change and its event can never be separated by a crash.

Everything that validates a transition or stamps a timestamp lives here. The
store above is only plumbing.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from voxforge_core.db.jobs import Job, JobEvent, JobStage
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.state import (
    JobState,
    StageState,
    check_job_transition,
    check_stage_transition,
    is_terminal,
)

__all__ = [
    "allocate_seq",
    "append_event",
    "dumps",
    "transition_job",
    "transition_stage",
]

#: A message that will not fit is truncated rather than dropped, because a
#: truncated stack trace still names the exception and a dropped one names
#: nothing. Generous, but bounded: an engine in a retry loop can otherwise
#: write a log line per attempt until the database is the size of the disk.
MAX_PAYLOAD_CHARS = 8_000


def _utcnow() -> datetime:
    return datetime.now(UTC)


def dumps(payload: dict[str, Any] | None) -> str:
    """Serialise an event payload, bounded and never raising.

    An event that cannot be serialised must not take down the state change it
    accompanies -- the transition is the important half. Anything unserialisable
    is replaced by a note saying so, which is at least a true statement about
    what happened.
    """
    try:
        text = json.dumps(payload or {}, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return json.dumps({"error": "payload was not serialisable"})
    if len(text) > MAX_PAYLOAD_CHARS:
        return json.dumps(
            {
                "truncated": True,
                "chars": len(text),
                "head": text[: MAX_PAYLOAD_CHARS - 200],
            }
        )
    return text


def allocate_seq(session: Session, job_id: str) -> int:
    """Take the next sequence number for a job.

    An atomic ``UPDATE ... SET next_seq = next_seq + 1`` followed by a read,
    rather than reading into Python and writing back. The read-modify-write
    version looks equivalent and is not: SQLite's default deferred transaction
    takes no write lock until the first write, so two sessions can both read
    the same value before either writes. The unique constraint on
    ``(job_id, seq)`` would then reject one of them -- correct, but as a
    confusing integrity error rather than as two distinct numbers.
    """
    session.execute(
        update(Job)
        .where(Job.id == job_id)
        .values(next_seq=Job.next_seq + 1)
        .execution_options(synchronize_session=False)
    )
    # Read back from the database rather than from the identity map, which the
    # Core update above has just made stale.
    allocated = session.execute(
        select(Job.next_seq).where(Job.id == job_id)
    ).scalar_one()
    return int(allocated) - 1


def append_event(
    session: Session,
    job_id: str,
    event_type: JobEventType,
    payload: dict[str, Any] | None = None,
) -> int:
    """Append one event and return its sequence number."""
    seq = allocate_seq(session, job_id)
    session.add(
        JobEvent(
            job_id=job_id,
            seq=seq,
            type=event_type.value,
            payload_json=dumps(payload),
        )
    )
    return seq


def transition_job(
    session: Session,
    job: Job,
    requested: JobState,
    *,
    event: JobEventType | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Move a job to a new state, stamping the timestamps that state implies.

    The timestamps are set here rather than by callers because the check
    constraint ties them to the state: a terminal job has a ``finished_at`` and
    a live one does not. Leaving that to call sites would mean every call site
    has to remember, and the one that forgets fails at commit time with a
    constraint name instead of a reason.
    """
    current = JobState(job.state)
    check_job_transition(current, requested)

    job.state = requested.value
    now = _utcnow()

    if requested is JobState.RUNNING and job.started_at is None:
        job.started_at = now
    if requested is JobState.CANCELLING and job.cancel_requested_at is None:
        job.cancel_requested_at = now

    if is_terminal(requested):
        job.finished_at = now
        # A finished job holds no worker. Left set, it would make recovery
        # consider a completed job for reclaiming.
        job.worker_pid = None
    else:
        # Covers the recovery path RUNNING -> QUEUED, where the constraint
        # requires the finish time to go back to null.
        job.finished_at = None

    if event is not None:
        append_event(session, job.id, event, payload)


def transition_stage(
    session: Session,
    stage: JobStage,
    requested: StageState,
    *,
    event: JobEventType | None = None,
    payload: dict[str, Any] | None = None,
    output: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    """Move a stage to a new state.

    ``output`` is written in this call, in the same transaction as the state
    change. ADR-016 makes that an invariant rather than a convenience: marking
    a stage complete before its output is durable would let a crash in the gap
    produce a resume that skips the stage and loses its work -- exactly the
    failure the checkpointing exists to prevent.
    """
    current = StageState(stage.state)
    check_stage_transition(current, requested)

    now = _utcnow()

    if output is not None:
        stage.output_json = dumps(output)
    if error is not None:
        stage.error = error[:MAX_PAYLOAD_CHARS]

    stage.state = requested.value

    if requested is StageState.RUNNING:
        stage.started_at = now
        stage.finished_at = None
    elif requested is StageState.PENDING:
        # An interrupted stage going back for another attempt. The item counter
        # is deliberately left alone: it is the within-stage checkpoint, and
        # clearing it here would throw away the partial work this whole
        # mechanism exists to keep.
        stage.started_at = None
        stage.finished_at = None
    elif is_terminal(requested):
        stage.finished_at = now
        if stage.started_at is None:
            # A skipped stage never ran, but a timeline with a finish and no
            # start reads as corrupt. Give it a zero-length interval instead.
            stage.started_at = now

    if event is not None:
        append_event(session, stage.job_id, event, payload)
