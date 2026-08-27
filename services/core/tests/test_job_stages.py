"""Stages, checkpoints, and resume.

Gap G3 in one file: a stage that has already run against these exact inputs is
skipped, a stage whose inputs changed runs again, and a stage interrupted
part-way keeps its item counter. The kill-and-relaunch integration test proves
the same thing through real processes; this proves the store underneath it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from voxforge_core.addressing import content_address
from voxforge_core.db.base import create_database_engine
from voxforge_core.db.jobs import Base
from voxforge_core.jobs.events import JobEventType
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore

STAGES = (StageSpec("prepare"), StageSpec("render"))


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    engine = create_database_engine(tmp_path / "jobs.db")
    Base.metadata.create_all(engine)
    return JobStore(engine)


def running_job(store: JobStore) -> str:
    job_id = store.create("synthesize", {"text": "hello"}, STAGES)
    store.claim_next(worker_pid=1)
    return job_id


def address(text: str) -> str:
    return content_address(
        text=text, engine_id="piper", engine_voice_id="en_US-lessac-medium"
    )


# -- the ordinary path --------------------------------------------------------


def test_a_stage_runs_then_completes_with_its_output(store: JobStore) -> None:
    job_id = running_job(store)

    started = store.stages.begin(job_id, 0, checkpoint_hash=address("hello"))
    assert started.state is StageState.RUNNING

    store.stages.complete(job_id, 0, {"segments": 4})

    job = store.get(job_id)
    assert job is not None
    assert job.stages[0].state is StageState.SUCCEEDED
    assert job.stages[0].output == {"segments": 4}
    assert job.stages[0].finished_at is not None


def test_the_output_and_the_completed_state_land_together(store: JobStore) -> None:
    """ADR-016's invariant, checked from the outside.

    There is no observable moment where a stage is SUCCEEDED and its output is
    absent, which is what makes discarding an unfinished stage on resume safe.
    """
    job_id = running_job(store)
    store.stages.begin(job_id, 0)
    store.stages.complete(job_id, 0, {"path": "takes/a.wav"})

    job = store.get(job_id)
    assert job is not None
    stage = job.stages[0]
    assert (stage.state is StageState.SUCCEEDED) == bool(stage.output)


# -- checkpoints --------------------------------------------------------------


def test_a_matching_checkpoint_skips_the_work(store: JobStore) -> None:
    job_id = running_job(store)
    checkpoint = address("hello")

    store.stages.begin(job_id, 0, checkpoint_hash=checkpoint)
    store.stages.complete(job_id, 0, {"segments": 4})

    # A second worker, resuming, asks for the same stage with the same inputs.
    resumed = store.stages.begin(job_id, 0, checkpoint_hash=checkpoint)

    assert resumed.state is StageState.SUCCEEDED
    assert resumed.output == {"segments": 4}


def test_resuming_does_not_add_a_second_started_event(store: JobStore) -> None:
    """A resume should not read as a re-run in the timeline."""
    job_id = running_job(store)
    checkpoint = address("hello")
    store.stages.begin(job_id, 0, checkpoint_hash=checkpoint)
    store.stages.complete(job_id, 0, {})

    before = len(store.events_after(job_id, limit=1000))
    store.stages.begin(job_id, 0, checkpoint_hash=checkpoint)
    after = store.events_after(job_id, limit=1000)

    assert len(after) == before


def test_a_changed_input_reopens_a_completed_stage(store: JobStore) -> None:
    """The same mechanism M6's incremental re-dub needs (gap G1).

    Changing the text changes the content address, so the stage is no longer
    considered done. Nothing about this is resume-specific -- which is the
    point of addressing by content rather than setting a done flag.
    """
    job_id = running_job(store)
    store.stages.begin(job_id, 0, checkpoint_hash=address("hello"))
    store.stages.complete(job_id, 0, {"segments": 4})

    reopened = store.stages.begin(job_id, 0, checkpoint_hash=address("goodbye"))

    assert reopened.state is StageState.RUNNING
    assert reopened.items_done == 0


def test_a_stage_with_no_checkpoint_always_runs(store: JobStore) -> None:
    """No address, no reuse. Silence is not a match."""
    job_id = running_job(store)
    store.stages.begin(job_id, 0)
    store.stages.complete(job_id, 0, {})

    assert store.stages.begin(job_id, 0).state is StageState.RUNNING


# -- within-stage checkpointing ----------------------------------------------


def test_item_progress_is_committed_not_buffered(store: JobStore) -> None:
    """Spec §9 asks for per-stage; ADR-016 goes per-item on purpose.

    A forty-minute synthesis checkpointed only at its boundary is atomic, and
    an interruption discards all of it -- the exact case where resume matters.
    """
    job_id = store.create("synthesize", {}, [StageSpec("render", items_total=500)])
    store.claim_next(worker_pid=1)
    store.stages.begin(job_id, 0)

    for done in (1, 2, 3):
        store.stages.progress(job_id, 0, done, message=f"segment {done}")

    job = store.get(job_id)
    assert job is not None
    assert job.stages[0].items_done == 3
    assert job.stages[0].fraction == pytest.approx(3 / 500)


def test_an_interrupted_stage_keeps_its_item_count(store: JobStore) -> None:
    """This is what makes recovery a resume rather than a restart."""
    job_id = store.create("synthesize", {}, [StageSpec("render", items_total=10)])
    store.claim_next(worker_pid=1)
    store.stages.begin(job_id, 0)
    store.stages.progress(job_id, 0, 6)

    # A crash: the stage is put back to PENDING by recovery, then reclaimed.
    store.stages.fail(job_id, 0, "worker vanished")
    resumed = store.stages.begin(job_id, 0)

    assert resumed.state is StageState.RUNNING
    assert resumed.items_done == 6
    assert resumed.checkpoint_hash is None


def test_progress_cannot_exceed_the_total(store: JobStore) -> None:
    """A double-counting resume is the likeliest way this goes wrong."""
    job_id = store.create("synthesize", {}, [StageSpec("render", items_total=4)])
    store.claim_next(worker_pid=1)
    store.stages.begin(job_id, 0)
    store.stages.progress(job_id, 0, 99)

    job = store.get(job_id)
    assert job is not None
    assert job.stages[0].items_done == 4


def test_completing_a_looping_stage_fills_its_counter(store: JobStore) -> None:
    """A finished stage showing 6 of 10 would be a progress bar that lies."""
    job_id = store.create("synthesize", {}, [StageSpec("render", items_total=10)])
    store.claim_next(worker_pid=1)
    store.stages.begin(job_id, 0)
    store.stages.progress(job_id, 0, 6)
    store.stages.complete(job_id, 0)

    job = store.get(job_id)
    assert job is not None
    assert job.stages[0].items_done == 10
    assert job.stages[0].fraction == 1.0


# -- progress reporting -------------------------------------------------------


def test_overall_progress_weights_stages_equally(store: JobStore) -> None:
    job_id = running_job(store)
    assert (job := store.get(job_id)) is not None
    assert job.progress == 0.0

    store.stages.begin(job_id, 0)
    store.stages.complete(job_id, 0, {})
    assert (job := store.get(job_id)) is not None
    assert job.progress == 0.5


def test_a_skipped_stage_counts_as_done_for_progress(store: JobStore) -> None:
    """Resumed work is finished work as far as the bar is concerned."""
    job_id = running_job(store)
    store.stages.skip(job_id, 0, reason="nothing to prepare")

    assert (job := store.get(job_id)) is not None
    assert job.stages[0].state is StageState.SKIPPED
    assert job.stages[0].fraction == 1.0
    assert store.events_after(job_id)[-1].type == JobEventType.STAGE_SKIPPED.value


def test_a_skipped_stage_gets_a_zero_length_interval_not_a_null_start(
    store: JobStore,
) -> None:
    """A finish with no start reads as corrupt to anything drawing a timeline."""
    job_id = running_job(store)
    store.stages.skip(job_id, 0, reason="cached")

    job = store.get(job_id)
    assert job is not None
    stage = job.stages[0]
    assert stage.started_at is not None
    assert stage.finished_at is not None
    assert stage.started_at == stage.finished_at


# -- cancellation -------------------------------------------------------------


def test_cancelling_a_queued_job_is_immediate(store: JobStore) -> None:
    """Nothing has started, so there is nothing to ask."""
    job_id = store.create("synthesize", {}, STAGES)
    assert store.request_cancel(job_id) is JobState.CANCELLED

    assert (job := store.get(job_id)) is not None
    assert job.finished_at is not None


def test_cancelling_a_running_job_waits_for_the_worker(store: JobStore) -> None:
    """The gap between asking and stopping is where an engine still burns CPU.

    A distinct state rather than a flag, so the interface can say so.
    """
    job_id = running_job(store)
    assert store.request_cancel(job_id) is JobState.CANCELLING
    assert store.cancel_requested(job_id) is True

    assert (job := store.get(job_id)) is not None
    assert job.finished_at is None

    store.stages.begin(job_id, 0)
    store.confirm_cancelled(job_id)

    assert (job := store.get(job_id)) is not None
    assert job.state is JobState.CANCELLED
    assert job.stages[0].state is StageState.CANCELLED


def test_cancelling_a_finished_job_is_late_not_an_error(store: JobStore) -> None:
    job_id = running_job(store)
    store.succeed(job_id)
    assert store.request_cancel(job_id) is JobState.SUCCEEDED


def test_cancelling_twice_is_idempotent(store: JobStore) -> None:
    job_id = running_job(store)
    assert store.request_cancel(job_id) is JobState.CANCELLING
    assert store.request_cancel(job_id) is JobState.CANCELLING
