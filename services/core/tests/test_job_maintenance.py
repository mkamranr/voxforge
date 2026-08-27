"""Recovering abandoned jobs, and keeping the event log bounded.

The recovery half is gap G3 seen from the store's side: a worker that vanished
without a word leaves a job claiming a stage it never finished, and the next
start has to notice.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_core.db.base import create_database_engine, session_scope
from voxforge_core.db.jobs import Base, Job, JobEvent
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.maintenance import (
    MAX_ATTEMPTS,
    RETENTION_DAYS,
    prune_events,
    recover_abandoned,
)
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore

STAGES = (StageSpec("prepare"), StageSpec("render", items_total=10))

NOTHING_IS_ALIVE = {"is_alive": lambda _pid: False}
EVERYTHING_IS_ALIVE = {"is_alive": lambda _pid: True}


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    created = create_database_engine(tmp_path / "jobs.db")
    Base.metadata.create_all(created)
    return created


@pytest.fixture
def store(engine: Engine) -> JobStore:
    return JobStore(engine)


# -- recovery -----------------------------------------------------------------


def test_a_job_whose_worker_vanished_goes_back_to_the_queue(
    engine: Engine, store: JobStore
) -> None:
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=99_999)
    store.stages.begin(job_id, 0)

    assert recover_abandoned(engine, **NOTHING_IS_ALIVE) == [job_id]

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.QUEUED
    assert job.worker_pid is None
    assert job.stages[0].state is StageState.PENDING
    assert job.stages[0].started_at is None


def test_a_job_with_a_live_worker_is_left_alone(
    engine: Engine, store: JobStore
) -> None:
    """Recovery running while a worker is mid-job must not steal its work."""
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)

    assert recover_abandoned(engine, **EVERYTHING_IS_ALIVE) == []
    assert (job := store.get(job_id)) is not None
    assert job.state is JobState.RUNNING


def test_a_completed_stage_survives_recovery(engine: Engine, store: JobStore) -> None:
    """Resume, not restart. This is the whole point of ADR-016's G3 claim.

    Safe only because of the write-then-mark invariant: a stage is SUCCEEDED
    only once its output is durable, so an unfinished one has no output anyone
    has depended on.
    """
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=99_999)
    store.stages.begin(job_id, 0)
    store.stages.complete(job_id, 0, {"segments": 7})
    store.stages.begin(job_id, 1)
    store.stages.progress(job_id, 1, 4)

    recover_abandoned(engine, **NOTHING_IS_ALIVE)

    job = store.get(job_id)
    assert job is not None
    assert job.stages[0].state is StageState.SUCCEEDED
    assert job.stages[0].output == {"segments": 7}
    # The interrupted stage keeps its counter: a kill costs the item in flight,
    # not the stage. Spec §9 asks for at most one stage; this is better.
    assert job.stages[1].state is StageState.PENDING
    assert job.stages[1].items_done == 4


def test_recovery_is_visible_in_the_timeline(engine: Engine, store: JobStore) -> None:
    """A job that silently restarts is a job nobody can explain afterwards."""
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=99_999)
    recover_abandoned(engine, **NOTHING_IS_ALIVE)

    types = [event.type for event in store.events_after(job_id)]
    assert JobEventType.RECOVERED.value in types


def test_a_job_killed_mid_cancel_ends_cancelled_not_requeued(
    engine: Engine, store: JobStore
) -> None:
    """The user asked for it to stop, and it stopped.

    Left in CANCELLING it would be stuck forever, since the worker that would
    have confirmed is gone. Requeued, it would restart work that was
    explicitly cancelled -- a worse outcome than the crash.
    """
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=99_999)
    store.stages.begin(job_id, 0)
    store.request_cancel(job_id)

    assert recover_abandoned(engine, **NOTHING_IS_ALIVE) == [job_id]
    assert (job := store.get(job_id)) is not None
    assert job.state is JobState.CANCELLED
    assert job.finished_at is not None
    assert job.stages[0].state is StageState.CANCELLED


def test_a_job_that_keeps_killing_its_worker_eventually_fails(
    engine: Engine, store: JobStore
) -> None:
    """Resume is only useful if it terminates.

    Without the attempt bound the symptom is a worker restart loop with no
    failed job to point at, which is a much harder thing to diagnose than a
    job that says it gave up.
    """
    job_id = store.create("synthesize", {}, STAGES)

    for _ in range(MAX_ATTEMPTS):
        store.claim_next(worker_pid=99_999)
        recover_abandoned(engine, **NOTHING_IS_ALIVE)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert job.attempts == MAX_ATTEMPTS
    assert "not retried again" in (job.error or "")


def test_recovery_is_idempotent(engine: Engine, store: JobStore) -> None:
    """It runs on every start; a second pass must find nothing to do."""
    store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=99_999)

    assert len(recover_abandoned(engine, **NOTHING_IS_ALIVE)) == 1
    assert recover_abandoned(engine, **NOTHING_IS_ALIVE) == []


def test_a_queued_or_finished_job_is_never_touched(
    engine: Engine, store: JobStore
) -> None:
    done = store.create("synthesize", {}, STAGES)
    store.create("synthesize", {}, STAGES)
    # claim_next is FIFO, so this takes `done` -- the one about to succeed.
    store.claim_next(worker_pid=99_999)
    store.succeed(done)

    assert recover_abandoned(engine, **NOTHING_IS_ALIVE) == []


# -- retention ----------------------------------------------------------------


def finish_at(engine: Engine, job_id: str, when: datetime) -> None:
    with session_scope(engine) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.finished_at = when


def test_events_for_an_old_finished_job_are_pruned(
    engine: Engine, store: JobStore
) -> None:
    """An unbounded log grows until someone files a slowness ticket."""
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    store.succeed(job_id)
    finish_at(engine, job_id, datetime.now(UTC) - timedelta(days=RETENTION_DAYS + 1))

    assert prune_events(engine) > 0
    assert store.events_after(job_id) == []
    # The job itself stays. Its outcome is the durable part; the blow-by-blow
    # is the part with an expiry date.
    assert store.get(job_id) is not None


def test_a_recently_finished_job_keeps_its_events(
    engine: Engine, store: JobStore
) -> None:
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    store.succeed(job_id)

    assert prune_events(engine) == 0
    assert store.events_after(job_id) != []


def test_a_live_job_is_never_pruned_however_old(
    engine: Engine, store: JobStore
) -> None:
    """A long job is not a stale one, and losing its start would be worse."""
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    with session_scope(engine) as session:
        for event in session.query(JobEvent).all():
            event.created_at = datetime.now(UTC) - timedelta(days=365)

    assert prune_events(engine) == 0
    assert store.events_after(job_id) != []


def test_pruning_can_be_asked_about_a_different_day(
    engine: Engine, store: JobStore
) -> None:
    """``now`` is injectable so the test does not have to wait a week."""
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    store.succeed(job_id)

    later = datetime.now(UTC) + timedelta(days=RETENTION_DAYS + 1)
    assert prune_events(engine, now=later) > 0
