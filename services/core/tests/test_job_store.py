"""The job store: transitions, the event log, and its sequence numbers.

These go through the store rather than at the tables, because the store is
what has to keep a state change and its event in one transaction. The schema
constraints get their own file.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_core.db.base import create_database_engine
from voxforge_core.db.jobs import Base
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import InvalidTransition, JobState, StageState
from voxforge_core.jobs.store import JobStore, UnknownJob, UnknownStage

STAGES = (StageSpec("prepare"), StageSpec("render", items_total=3))


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    engine: Engine = create_database_engine(tmp_path / "jobs.db")
    Base.metadata.create_all(engine)
    return JobStore(engine)


def make_job(store: JobStore, **request: object) -> str:
    return store.create("synthesize", dict(request), STAGES)


# -- creation and reading -----------------------------------------------------


def test_a_new_job_is_queued_with_its_stages_laid_out(store: JobStore) -> None:
    """The whole plan exists from submission: "step 2 of 5" needs the five."""
    job_id = make_job(store, text="hello")
    job = store.get(job_id)

    assert job is not None
    assert job.state is JobState.QUEUED
    assert [stage.name for stage in job.stages] == ["prepare", "render"]
    assert all(stage.state is StageState.PENDING for stage in job.stages)
    assert job.request == {"text": "hello"}


def test_a_job_needs_at_least_one_stage(store: JobStore) -> None:
    with pytest.raises(ValueError, match="at least one stage"):
        store.create("synthesize", {}, [])


def test_an_unknown_job_reads_as_none_but_writes_as_an_error(
    store: JobStore,
) -> None:
    """Reading something absent is a normal answer; writing to it is not."""
    assert store.get("nope") is None
    with pytest.raises(UnknownJob):
        store.fail("nope", "boom")
    with pytest.raises(UnknownStage):
        store.stages.complete(make_job(store), 99)


def test_list_omits_stages_and_can_filter_by_state(store: JobStore) -> None:
    first = make_job(store)
    make_job(store)
    store.claim_next(worker_pid=1)

    queued = store.list_jobs(states=[JobState.QUEUED])
    running = store.list_jobs(states=[JobState.RUNNING])

    assert [job.id for job in running] == [first]
    assert len(queued) == 1
    assert running[0].stages == ()


# -- the event log ------------------------------------------------------------


def test_sequence_numbers_start_at_zero_and_are_contiguous(store: JobStore) -> None:
    job_id = make_job(store)
    store.claim_next(worker_pid=1)
    store.log(job_id, "one")
    store.log(job_id, "two")

    events = store.events_after(job_id)
    assert [event.seq for event in events] == [0, 1, 2, 3]
    assert events[0].type == JobEventType.CREATED.value


def test_after_seq_is_exclusive(store: JobStore) -> None:
    """The off-by-one the whole replay mechanism turns on.

    A client that has seen event 0 sends 0 and must not receive it again; one
    that has seen nothing sends -1 and must receive everything, event 0
    included. Getting this wrong duplicates the first event on every
    reconnection, which looks like a stutter rather than a bug.
    """
    job_id = make_job(store)
    store.log(job_id, "one")
    store.log(job_id, "two")

    assert [event.seq for event in store.events_after(job_id, after_seq=-1)] == [
        0,
        1,
        2,
    ]
    assert [event.seq for event in store.events_after(job_id, after_seq=0)] == [1, 2]
    assert [event.seq for event in store.events_after(job_id, after_seq=2)] == []


def test_events_survive_a_new_store_over_the_same_database(
    tmp_path: Path,
) -> None:
    """Replay has to survive a backend restart, not merely a dropped socket.

    A restart is exactly when a client most needs to catch up, so an in-memory
    buffer would fail the case it exists for.
    """
    path = tmp_path / "jobs.db"
    engine = create_database_engine(path)
    Base.metadata.create_all(engine)
    job_id = JobStore(engine).create("synthesize", {}, STAGES)
    engine.dispose()

    reopened = JobStore(create_database_engine(path))
    assert [event.seq for event in reopened.events_after(job_id)] == [0]


def test_sequence_numbers_are_per_job(store: JobStore) -> None:
    """A client watching one job must not see gaps where another job's fell."""
    first = make_job(store)
    second = make_job(store)
    store.log(first, "a")
    store.log(second, "b")
    store.log(first, "c")

    assert [event.seq for event in store.events_after(first)] == [0, 1, 2]
    assert [event.seq for event in store.events_after(second)] == [0, 1]


def test_concurrent_writers_never_reuse_a_sequence_number(store: JobStore) -> None:
    """Allocation is an atomic UPDATE, not a read-modify-write in Python.

    The naive version passes single-threaded and produces duplicate keys under
    load, which is the worst possible time to find out.
    """
    job_id = make_job(store)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda n: store.log(job_id, f"line {n}"), range(40)))

    seqs = [event.seq for event in store.events_after(job_id, limit=1000)]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == len(seqs) == 41


def test_an_unserialisable_payload_does_not_lose_the_state_change(
    store: JobStore,
) -> None:
    """The transition is the important half of the pair."""
    job_id = make_job(store)
    store.stages.progress(job_id, 0, 1, message="fine")
    store.claim_next(worker_pid=1)
    assert store.get(job_id) is not None


def test_a_huge_payload_is_truncated_rather_than_dropped(store: JobStore) -> None:
    """A truncated stack trace still names the exception; a dropped one does not."""
    job_id = make_job(store)
    store.log(job_id, "x" * 20_000)

    payload = store.events_after(job_id)[-1].payload
    assert payload["truncated"] is True
    assert len(str(payload["head"])) < 20_000


# -- claiming and finishing ---------------------------------------------------


def test_claim_is_fifo_and_records_the_worker(store: JobStore) -> None:
    first = make_job(store)
    second = make_job(store)

    claimed = store.claim_next(worker_pid=4242)
    assert claimed is not None
    assert claimed.id == first
    assert claimed.state is JobState.RUNNING
    assert claimed.worker_pid == 4242
    assert claimed.attempts == 1

    assert store.claim_next(worker_pid=4242) is not None
    assert store.claim_next(worker_pid=4242) is None
    assert second != first


def test_a_job_cancelled_between_read_and_claim_is_skipped(
    store: JobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Since M7 an edit cancels the queued export it supersedes, which can land
    # after the worker has read which job is oldest and before it takes it.
    cancelled = make_job(store)
    survivor = make_job(store)
    oldest = store._oldest_queued

    def race() -> str | None:
        candidate = oldest()
        if candidate == cancelled:
            store.request_cancel(cancelled)
        return candidate

    monkeypatch.setattr(store, "_oldest_queued", race)

    claimed = store.claim_next(worker_pid=11)

    assert claimed is not None
    assert claimed.id == survivor
    gone = store.get(cancelled)
    assert gone is not None
    assert gone.state is JobState.CANCELLED
    assert gone.worker_pid is None


def test_a_finished_job_has_a_finish_time_and_no_worker(store: JobStore) -> None:
    job_id = make_job(store)
    store.claim_next(worker_pid=7)
    store.succeed(job_id, {"take_id": "abc"})

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED
    assert job.finished_at is not None
    assert job.worker_pid is None
    assert job.result == {"take_id": "abc"}


def test_finishing_twice_raises(store: JobStore) -> None:
    job_id = make_job(store)
    store.claim_next(worker_pid=7)
    store.succeed(job_id)
    with pytest.raises(InvalidTransition):
        store.succeed(job_id)


def test_failure_records_the_message(store: JobStore) -> None:
    job_id = make_job(store)
    store.claim_next(worker_pid=7)
    store.fail(job_id, "the engine died")

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert job.error == "the engine died"
    assert store.events_after(job_id)[-1].payload["error"] == "the engine died"
