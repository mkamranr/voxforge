"""The worker loop, driven in-process with fake job kinds.

No subprocesses here: the loop's job is to turn every possible outcome of a
stage into a stored state, and that is exactly what a fake definition can
exercise. Process lifetime is tested separately, where it actually lives.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from voxforge_core.db.base import create_database_engine
from voxforge_core.db.jobs import Base
from voxforge_core.jobs.definitions import (
    JobCancelled,
    JobContext,
    JobDefinition,
    JobRegistry,
    StageDefinition,
)
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore
from voxforge_worker.loop import WorkerLoop


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    engine = create_database_engine(tmp_path / "jobs.db")
    Base.metadata.create_all(engine)
    return JobStore(engine)


def ok_stage(name: str, value: object = "done") -> StageDefinition:
    def run(_context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        return {**previous, name: value}

    return StageDefinition(name=name, run=run)


def exploding_stage(name: str, message: str) -> StageDefinition:
    def run(_context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        raise RuntimeError(message)

    return StageDefinition(name=name, run=run)


def counting_stage(name: str, items: int) -> StageDefinition:
    """A stage that loops and checkpoints per item, like a real render."""

    def run(context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        for index in range(items):
            context.check_cancelled()
            context.progress(index + 1, message=f"item {index + 1}")
        return {"items": items}

    return StageDefinition(name=name, run=run, items_total=items)


def registry_with(*stages: StageDefinition, kind: str = "fake") -> JobRegistry:
    registry = JobRegistry()
    registry.register(JobDefinition(kind=kind, stages=tuple(stages)))
    return registry


def loop_for(store: JobStore, registry: JobRegistry, tmp_path: Path) -> WorkerLoop:
    return WorkerLoop(store, registry, tmp_path)


def create(store: JobStore, registry: JobRegistry, kind: str = "fake") -> str:
    return store.create(kind, {"text": "hello"}, registry.specs(kind))


# -- the ordinary path --------------------------------------------------------


def test_a_job_runs_every_stage_and_succeeds(store: JobStore, tmp_path: Path) -> None:
    registry = registry_with(ok_stage("first"), ok_stage("second"))
    job_id = create(store, registry)

    assert loop_for(store, registry, tmp_path).run_once() is True

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED
    assert job.result == {"first": "done", "second": "done"}
    assert all(stage.state is StageState.SUCCEEDED for stage in job.stages)


def test_an_empty_queue_is_not_an_error(store: JobStore, tmp_path: Path) -> None:
    assert loop_for(store, registry_with(ok_stage("a")), tmp_path).run_once() is False


def test_each_stage_sees_the_previous_one_s_output(
    store: JobStore, tmp_path: Path
) -> None:
    def second(_context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        return {"saw": previous.get("first")}

    registry = registry_with(
        ok_stage("first", value=42), StageDefinition("second", second)
    )
    job_id = create(store, registry)
    loop_for(store, registry, tmp_path).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.result == {"saw": 42}


# -- failure ------------------------------------------------------------------


def test_a_failing_stage_fails_the_job_and_names_itself(
    store: JobStore, tmp_path: Path
) -> None:
    registry = registry_with(ok_stage("first"), exploding_stage("second", "no model"))
    job_id = create(store, registry)
    loop_for(store, registry, tmp_path).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert "stage 1 (second)" in (job.error or "")
    # The stage that broke is marked, not just the job. Otherwise a five-stage
    # job reports a failure with no indication of where.
    assert job.stages[0].state is StageState.SUCCEEDED
    assert job.stages[1].state is StageState.FAILED


def test_an_unknown_kind_fails_the_job_rather_than_hanging(
    store: JobStore, tmp_path: Path
) -> None:
    """A job nothing can run must not sit in the queue forever."""
    registry = registry_with(ok_stage("a"))
    job_id = store.create("nonesuch", {}, registry.specs("fake"))

    loop_for(store, registry, tmp_path).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert "nonesuch" in (job.error or "")
    assert "fake" in (job.error or "")


def test_nothing_escapes_the_loop(store: JobStore, tmp_path: Path) -> None:
    """An exception reaching the loop would strand the job as RUNNING.

    Recovery cannot help with that: it only reclaims jobs whose worker is gone,
    and this one is alive and well. The job would sit there until someone
    killed the worker.
    """

    def hostile(_context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        raise BaseExceptionGroup("odd", [ValueError("very odd")])

    registry = registry_with(StageDefinition("weird", hostile))
    job_id = create(store, registry)

    loop_for(store, registry, tmp_path).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED


# -- cancellation -------------------------------------------------------------


def test_a_cancelled_job_stops_between_items(store: JobStore, tmp_path: Path) -> None:
    """Not between stages. For a long render those are the same thing."""
    registry = registry_with(counting_stage("render", 100))
    job_id = create(store, registry)

    store.claim_next(worker_pid=1)
    store.request_cancel(job_id)
    # Put it back so the loop can claim it, with the cancel already pending.
    store.stages.begin(job_id, 0)

    loop = loop_for(store, registry, tmp_path)
    context = JobContext(
        job_id=job_id,
        kind="fake",
        request={},
        store=store,
        data_dir=tmp_path,
        is_cancelled=lambda: True,
    )
    with pytest.raises(JobCancelled):
        registry.get("fake").stages[0].run(context, {})

    loop._confirm_cancelled(job_id)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.CANCELLED
    assert job.stages[0].state is StageState.CANCELLED


def test_a_job_cancelled_before_it_starts_never_runs(
    store: JobStore, tmp_path: Path
) -> None:
    ran: list[str] = []

    def record(_context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        ran.append("yes")
        return {}

    registry = registry_with(StageDefinition("work", record))
    job_id = create(store, registry)
    store.request_cancel(job_id)

    assert loop_for(store, registry, tmp_path).run_once() is False
    assert ran == []
    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.CANCELLED


# -- progress -----------------------------------------------------------------


def test_item_progress_reaches_the_store(store: JobStore, tmp_path: Path) -> None:
    registry = registry_with(counting_stage("render", 5))
    job_id = create(store, registry)
    loop_for(store, registry, tmp_path).run_once()

    events = [
        event
        for event in store.events_after(job_id, limit=1000)
        if event.type == "stage.progress"
    ]
    assert len(events) == 5
    assert events[-1].payload["items_done"] == 5


# -- cancellation reaching a blocked engine call -------------------------------


def blocking_stage(name: str, released: object) -> StageDefinition:
    """A stage that blocks in one long call, the way transcription does.

    The between-items check cannot help here: there are no items. Only
    something outside the stage can interrupt it.
    """

    def run(_context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        if not released.wait(timeout=10):  # type: ignore[attr-defined]
            raise AssertionError("nothing interrupted the blocked call")
        raise RuntimeError("engine went away")

    return StageDefinition(name=name, run=run)


def test_a_cancel_interrupts_a_stage_with_no_items(
    store: JobStore, tmp_path: Path
) -> None:
    """ADR-015's "cancellation that actually kills subprocesses".

    An hour of transcription is a single blocking request. Without the
    watchdog a user pressing Cancel watches nothing happen until it finishes.
    """
    import threading

    released = threading.Event()
    registry = registry_with(blocking_stage("transcribe", released))
    job_id = create(store, registry)

    stopped: list[str] = []

    def stop_engines() -> None:
        stopped.append("yes")
        # What stopping a real engine does to a blocked call: it returns.
        released.set()

    loop = WorkerLoop(
        store,
        registry,
        tmp_path,
        stop_engines=stop_engines,
    )

    def cancel_shortly() -> None:
        for _ in range(100):
            job = store.get(job_id)
            if job is not None and job.state is JobState.RUNNING:
                store.request_cancel(job_id)
                return
            time.sleep(0.02)

    threading.Thread(target=cancel_shortly, daemon=True).start()
    loop.run_once()

    assert stopped == ["yes"], "the watchdog never stopped the engine"
    job = store.get(job_id)
    assert job is not None
    # Cancelled, not failed. The engine crashed because we killed it, and
    # reporting that as a failure would be the wrong answer to someone who
    # asked for the job to stop.
    assert job.state is JobState.CANCELLED, job.error


def test_without_a_stop_hook_nothing_is_killed(store: JobStore, tmp_path: Path) -> None:
    """The watchdog is opt-in.

    A loop with no way to stop an engine must not pretend otherwise -- and an
    in-process test registry has no engine to stop.
    """
    registry = registry_with(ok_stage("quick"))
    job_id = create(store, registry)

    WorkerLoop(store, registry, tmp_path).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED
