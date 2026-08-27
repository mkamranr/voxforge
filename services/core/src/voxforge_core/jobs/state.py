"""Job and stage states, and the transitions between them.

Kept as data rather than as scattered ``if`` statements so that the set of
legal moves can be read in one place and asserted against in tests. An illegal
transition raises rather than being ignored: a job that silently declines to
change state is a job that hangs, and a hang is much harder to diagnose than an
exception naming both states.

See docs/decisions/ADR-016-job-store.md.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "TERMINAL_JOB_STATES",
    "TERMINAL_STAGE_STATES",
    "InvalidTransition",
    "JobState",
    "StageState",
    "check_job_transition",
    "check_stage_transition",
    "is_terminal",
]


class JobState(StrEnum):
    """Where a job is in its life."""

    QUEUED = "queued"
    RUNNING = "running"
    #: Cancellation has been requested and the worker has not yet acknowledged
    #: it. A distinct state rather than a flag, because the gap between asking
    #: and stopping is where an engine subprocess is still burning CPU, and the
    #: interface has to be able to say so.
    CANCELLING = "cancelling"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StageState(StrEnum):
    """Where one stage of a job is."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    #: The checkpoint matched, so the stage's work was not repeated. Distinct
    #: from SUCCEEDED on purpose: "resumed past this" and "ran this" are
    #: different facts, and collapsing them would make a resume indistinguish-
    #: able from a re-run in the timeline.
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


TERMINAL_JOB_STATES: frozenset[JobState] = frozenset(
    {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}
)

TERMINAL_STAGE_STATES: frozenset[StageState] = frozenset(
    {
        StageState.SUCCEEDED,
        StageState.FAILED,
        StageState.SKIPPED,
        StageState.CANCELLED,
    }
)


#: Legal job transitions.
#:
#: CANCELLING -> SUCCEEDED and CANCELLING -> FAILED are deliberately legal.
#: Cancellation is a request sent to another process; a job can finish between
#: the request being written and the worker reading it. Forbidding those
#: transitions would mean either discarding a completed result or recording an
#: outcome that did not happen, and both are worse than admitting the race.
_JOB_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED, JobState.FAILED}),
    JobState.RUNNING: frozenset(
        {
            JobState.CANCELLING,
            JobState.SUCCEEDED,
            JobState.FAILED,
            # A worker that dies without a word leaves a RUNNING row. Recovery
            # moves it straight to CANCELLED or requeues it; see the store.
            JobState.QUEUED,
        }
    ),
    JobState.CANCELLING: frozenset(
        {JobState.CANCELLED, JobState.SUCCEEDED, JobState.FAILED}
    ),
    JobState.SUCCEEDED: frozenset(),
    JobState.FAILED: frozenset(),
    JobState.CANCELLED: frozenset(),
}


_STAGE_TRANSITIONS: dict[StageState, frozenset[StageState]] = {
    StageState.PENDING: frozenset(
        {
            StageState.RUNNING,
            StageState.SKIPPED,
            StageState.CANCELLED,
            StageState.FAILED,
        }
    ),
    StageState.RUNNING: frozenset(
        {
            StageState.SUCCEEDED,
            StageState.FAILED,
            StageState.CANCELLED,
            # An interrupted stage goes back to PENDING on resume. Its partial
            # work survives in its item counter, so this is not lost progress.
            StageState.PENDING,
        }
    ),
    # Every terminal stage state can go back to PENDING, and that is the one
    # place where stages differ from jobs on purpose.
    #
    # A job is terminal for good: nothing may move a finished job. A stage is
    # only terminal *within an attempt*. Because stages are keyed by a content
    # address, a completed stage whose inputs changed is no longer completed --
    # reopening it is not an error but the mechanism gap G1's incremental
    # re-dub is built on (ADR-016). TERMINAL_STAGE_STATES still means "not in
    # flight", which is what decides whether a finish time is stamped.
    StageState.SUCCEEDED: frozenset({StageState.PENDING}),
    StageState.FAILED: frozenset({StageState.PENDING}),
    StageState.SKIPPED: frozenset({StageState.PENDING}),
    StageState.CANCELLED: frozenset({StageState.PENDING}),
}


class InvalidTransition(RuntimeError):
    """A state change that the machine does not allow."""

    def __init__(self, subject: str, current: str, requested: str) -> None:
        """Name both states -- a bare "invalid transition" explains nothing."""
        super().__init__(f"{subject} cannot move from {current!r} to {requested!r}")
        self.current = current
        self.requested = requested


def is_terminal(state: JobState | StageState) -> bool:
    """Whether nothing further will happen to something in this state."""
    if isinstance(state, JobState):
        return state in TERMINAL_JOB_STATES
    return state in TERMINAL_STAGE_STATES


def check_job_transition(current: JobState, requested: JobState) -> None:
    """Raise unless a job may move from ``current`` to ``requested``.

    A no-op transition (``current == requested``) is rejected rather than
    quietly allowed. Setting a state to the value it already holds means
    something has lost track of where it is, and the second caller to mark a
    job succeeded is usually a bug worth hearing about.
    """
    if requested not in _JOB_TRANSITIONS[current]:
        raise InvalidTransition("job", current.value, requested.value)


def check_stage_transition(current: StageState, requested: StageState) -> None:
    """Raise unless a stage may move from ``current`` to ``requested``."""
    if requested not in _STAGE_TRANSITIONS[current]:
        raise InvalidTransition("stage", current.value, requested.value)
