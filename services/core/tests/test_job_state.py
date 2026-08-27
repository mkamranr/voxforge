"""The job and stage state machines.

Pure logic, so these run without a database. The value is in the exhaustive
pass: every state pair is tried, and the ones the machine allows are asserted
against a list written out by hand. A transition added by accident -- by
editing the wrong frozenset -- fails here rather than showing up as a job that
can be marked succeeded twice.
"""

from __future__ import annotations

import itertools

import pytest

from voxforge_core.jobs.state import (
    TERMINAL_JOB_STATES,
    TERMINAL_STAGE_STATES,
    InvalidTransition,
    JobState,
    StageState,
    check_job_transition,
    check_stage_transition,
    is_terminal,
)

#: Written out rather than imported from the module under test, so the test
#: disagrees with the implementation when the implementation changes.
LEGAL_JOB_MOVES = {
    (JobState.QUEUED, JobState.RUNNING),
    (JobState.QUEUED, JobState.CANCELLED),
    (JobState.QUEUED, JobState.FAILED),
    (JobState.RUNNING, JobState.CANCELLING),
    (JobState.RUNNING, JobState.SUCCEEDED),
    (JobState.RUNNING, JobState.FAILED),
    (JobState.RUNNING, JobState.QUEUED),
    (JobState.CANCELLING, JobState.CANCELLED),
    (JobState.CANCELLING, JobState.SUCCEEDED),
    (JobState.CANCELLING, JobState.FAILED),
}

LEGAL_STAGE_MOVES = {
    (StageState.PENDING, StageState.RUNNING),
    (StageState.PENDING, StageState.SKIPPED),
    (StageState.PENDING, StageState.CANCELLED),
    (StageState.PENDING, StageState.FAILED),
    (StageState.RUNNING, StageState.SUCCEEDED),
    (StageState.RUNNING, StageState.FAILED),
    (StageState.RUNNING, StageState.CANCELLED),
    (StageState.RUNNING, StageState.PENDING),
    # Every terminal stage state can be reopened -- see the contrast test with
    # jobs below.
    (StageState.SUCCEEDED, StageState.PENDING),
    (StageState.FAILED, StageState.PENDING),
    (StageState.SKIPPED, StageState.PENDING),
    (StageState.CANCELLED, StageState.PENDING),
}


@pytest.mark.parametrize(
    ("current", "requested"), list(itertools.product(JobState, JobState))
)
def test_job_transitions_match_the_declared_set(
    current: JobState, requested: JobState
) -> None:
    if (current, requested) in LEGAL_JOB_MOVES:
        check_job_transition(current, requested)
        return
    with pytest.raises(InvalidTransition):
        check_job_transition(current, requested)


@pytest.mark.parametrize(
    ("current", "requested"), list(itertools.product(StageState, StageState))
)
def test_stage_transitions_match_the_declared_set(
    current: StageState, requested: StageState
) -> None:
    if (current, requested) in LEGAL_STAGE_MOVES:
        check_stage_transition(current, requested)
        return
    with pytest.raises(InvalidTransition):
        check_stage_transition(current, requested)


@pytest.mark.parametrize("state", list(TERMINAL_JOB_STATES))
def test_a_terminal_job_state_has_no_way_out(state: JobState) -> None:
    """Terminal means terminal. Nothing may move a finished job."""
    for requested in JobState:
        with pytest.raises(InvalidTransition):
            check_job_transition(state, requested)


def test_a_state_cannot_transition_to_itself() -> None:
    """Setting a state to the value it already holds is a bug, not a no-op.

    The second caller to mark a job succeeded has lost track of where it is,
    and swallowing that would hide it.
    """
    for state in JobState:
        with pytest.raises(InvalidTransition):
            check_job_transition(state, state)


def test_the_cancel_race_is_representable() -> None:
    """A job can finish between the cancel request and the worker reading it.

    Forbidding CANCELLING -> SUCCEEDED would force a choice between discarding
    a real result and recording an outcome that did not happen. ADR-016 takes
    neither; this asserts that.
    """
    check_job_transition(JobState.CANCELLING, JobState.SUCCEEDED)
    check_job_transition(JobState.CANCELLING, JobState.FAILED)


def test_the_error_names_both_states() -> None:
    """A bare "invalid transition" tells a reader nothing."""
    with pytest.raises(InvalidTransition, match=r"'succeeded'.*'running'"):
        check_job_transition(JobState.SUCCEEDED, JobState.RUNNING)


def test_is_terminal_agrees_with_the_sets() -> None:
    for state in JobState:
        assert is_terminal(state) is (state in TERMINAL_JOB_STATES)
    for stage_state in StageState:
        assert is_terminal(stage_state) is (stage_state in TERMINAL_STAGE_STATES)


def test_a_skipped_stage_is_terminal_but_distinct_from_succeeded() -> None:
    """Resume has to be visible as resume, not disguised as a re-run."""
    assert StageState.SKIPPED in TERMINAL_STAGE_STATES
    assert StageState.SKIPPED is not StageState.SUCCEEDED


@pytest.mark.parametrize("state", sorted(TERMINAL_STAGE_STATES))
def test_a_terminal_stage_can_be_reopened_where_a_terminal_job_cannot(
    state: StageState,
) -> None:
    """The one place stages and jobs deliberately differ.

    A finished job is finished. A finished *stage* is only finished for one
    attempt: stages are keyed by a content address, so a completed stage whose
    inputs changed is no longer completed. That is gap G1's re-dub mechanism
    rather than a hole in the machine, and asserting it here keeps it a
    decision instead of an oversight.
    """
    check_stage_transition(state, StageState.PENDING)
    with pytest.raises(InvalidTransition):
        check_job_transition(JobState.SUCCEEDED, JobState.QUEUED)
