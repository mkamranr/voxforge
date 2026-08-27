"""The vocabulary of the job event log.

Deliberately *not* a database CHECK constraint. Event types will grow with
every job kind, and a constraint would make adding a log line a migration --
friction with no safety to show for it, because an unrecognised event type in a
diagnostic log is not corruption. The enum is the contract for producers; a
consumer that meets something newer than itself should ignore it, not fail.

See docs/decisions/ADR-016-job-store.md.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["JobEventType"]


class JobEventType(StrEnum):
    """What happened. One value per thing a client might want to react to."""

    #: The job row exists and is queued.
    CREATED = "job.created"
    #: A worker claimed it and began work.
    STARTED = "job.started"
    #: Cancellation requested; the worker has not acknowledged yet.
    CANCELLING = "job.cancelling"

    STAGE_STARTED = "stage.started"
    #: Progress within a stage. Carries ``items_done``/``items_total`` when the
    #: stage loops, and a fraction otherwise.
    STAGE_PROGRESS = "stage.progress"
    STAGE_SUCCEEDED = "stage.succeeded"
    #: The checkpoint matched and the work was not repeated. Separate from
    #: succeeded so a resume is visible as a resume in the timeline.
    STAGE_SKIPPED = "stage.skipped"
    STAGE_FAILED = "stage.failed"

    SUCCEEDED = "job.succeeded"
    FAILED = "job.failed"
    CANCELLED = "job.cancelled"

    #: A free-text line from the worker or an engine. Not a state change.
    LOG = "job.log"
    #: The job was found RUNNING with no live worker and was recovered.
    RECOVERED = "job.recovered"
