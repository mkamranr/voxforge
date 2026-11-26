"""The M4 job schema: jobs, their stages, and their event log.

Three tables, one purpose: make a job's progress durable enough that a
``kill -9`` costs at most the stage in flight, and legible enough that a client
reconnecting can catch up without having been present.

Two invariants here are load-bearing rather than tidy, both from ADR-016:

- **A stage's output and its SUCCEEDED state are written in the same
  transaction.** Marking first and writing after would let a crash in between
  produce a job that skips a stage on resume and silently drops its work --
  the failure gap G3 exists to prevent, reached from the other side.
- **Event sequence numbers are per job, and unique.** A global counter would
  put every job's stream on one contended row and would show a single-job
  client unexplained gaps where other jobs' events fell. The unique constraint
  is the backstop that turns a botched allocation into an error rather than a
  lost event.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from voxforge_core.db.base import Base, UtcDateTime
from voxforge_core.jobs.state import JobState, StageState

__all__ = ["Job", "JobEvent", "JobStage"]

#: Rendered from the enums, so adding a state cannot leave the database behind.
_JOB_STATES = ", ".join(f"'{member.value}'" for member in JobState)
_STAGE_STATES = ", ".join(f"'{member.value}'" for member in StageState)
_TERMINAL_JOB_STATES = ", ".join(
    f"'{member.value}'"
    for member in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED)
)


def _new_id() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Job(Base):
    """One unit of work with an ordered list of stages.

    ``state`` is a plain string column rather than a SQLAlchemy ``Enum``. M2
    learned that ``Enum`` stores the member *name* unless told otherwise, which
    silently defeated a check constraint written against values; storing the
    value directly removes the trap instead of working around it. The Python
    side still uses :class:`JobState` -- the store converts at the boundary.
    """

    __tablename__ = "job"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)

    #: What kind of work this is, e.g. ``transcribe`` or ``synthesize``. The
    #: registry in voxforge_core.jobs.definitions maps this to a stage list.
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default=JobState.QUEUED.value
    )

    #: The request that produced this job, as submitted. Kept verbatim so a
    #: resume after a restart does not depend on anything held in memory.
    request_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Failure message. Redacted at the boundary that writes it, never here --
    #: a column cannot know what is sensitive.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Next sequence number to hand out for this job's events. Incremented with
    #: an atomic UPDATE rather than read-modify-write in Python, so two writers
    #: cannot both see the same value.
    next_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    #: PID of the worker that claimed it, for recognising an abandoned job
    #: after a crash. Advisory only: PIDs are reused, so recovery also checks
    #: that the process is one of ours.
    worker_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)

    #: How many times a worker has claimed this job. Resume is only useful if
    #: it terminates: a job whose work reliably kills the worker would
    #: otherwise be recovered, reclaimed, and crash again forever, and the
    #: symptom would be a worker restart loop with no failed job to point at.
    #: Recovery gives up after MAX_ATTEMPTS and fails the job with a message
    #: saying so.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )
    started_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )

    stages: Mapped[list[JobStage]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="JobStage.position",
    )
    events: Mapped[list[JobEvent]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="JobEvent.seq",
    )

    __table_args__ = (
        Index("ix_job_state_created", "state", "created_at"),
        CheckConstraint(f"state IN ({_JOB_STATES})", name="ck_job_state"),
        CheckConstraint("next_seq >= 0", name="ck_job_next_seq"),
        CheckConstraint("attempts >= 0", name="ck_job_attempts"),
        # A terminal job has a finish time and a live one does not. Without
        # this, a job that ended without the timestamp being set looks
        # perpetually in flight to anything sorting by duration -- and the bug
        # surfaces as a wrong number rather than as an error.
        CheckConstraint(
            f"(state IN ({_TERMINAL_JOB_STATES}) AND finished_at IS NOT NULL) "
            f"OR (state NOT IN ({_TERMINAL_JOB_STATES}) AND finished_at IS NULL)",
            name="ck_job_finished_at_matches_state",
        ),
    )


class JobStage(Base):
    """One step of a job, and the checkpoint that lets it be skipped."""

    __tablename__ = "job_stage"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    job_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("job.id", ondelete="CASCADE"), nullable=False
    )

    #: Zero-based, and unique within the job: the order is data, not the order
    #: rows happen to come back in.
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default=StageState.PENDING.value
    )

    #: Content address of this stage's inputs, from voxforge_core.addressing.
    #: A stage whose recorded hash matches the one computed on resume has
    #: already been run against these exact inputs and is skipped. When an
    #: input changes the hash changes and the stage runs again -- which is the
    #: same mechanism M7's incremental re-dub needs (gap G1).
    checkpoint_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: Whatever the next stage needs from this one, as JSON. Written in the
    #: same transaction as the SUCCEEDED state, never before it.
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Populated only for stages that loop. ``items_done`` is the within-stage
    #: checkpoint: a killed synthesis resumes at the segment it reached rather
    #: than at the start of the stage.
    items_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    items_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    started_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped[Job] = relationship(back_populates="stages")

    __table_args__ = (
        UniqueConstraint("job_id", "position", name="uq_job_stage_position"),
        CheckConstraint(f"state IN ({_STAGE_STATES})", name="ck_job_stage_state"),
        CheckConstraint("position >= 0", name="ck_job_stage_position"),
        CheckConstraint("items_done >= 0", name="ck_job_stage_items_done"),
        # A stage cannot have done more items than it has. Cheap to state, and
        # it catches a resume that double-counts on restart -- which is the
        # most likely way this machinery goes wrong.
        CheckConstraint(
            "items_total IS NULL OR items_done <= items_total",
            name="ck_job_stage_items_within_total",
        ),
    )


class JobEvent(Base):
    """One entry in a job's append-only event log.

    Written in the same transaction as the state change it describes, so a
    client cannot observe an event for a transition the database does not have,
    nor miss one for a transition it does.
    """

    __tablename__ = "job_event"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    job_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("job.id", ondelete="CASCADE"), nullable=False
    )

    #: Monotonic within the job, starting at 0. This is what SSE's ``after_seq``
    #: refers to.
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    #: A JobEventType value. Not constrained in the database -- see
    #: voxforge_core.jobs.events for why.
    type: Mapped[str] = mapped_column(String(48), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )

    job: Mapped[Job] = relationship(back_populates="events")

    __table_args__ = (
        # Both the ordering index and the guarantee that a sequence number is
        # never handed out twice.
        UniqueConstraint("job_id", "seq", name="uq_job_event_seq"),
        CheckConstraint("seq >= 0", name="ck_job_event_seq"),
    )
