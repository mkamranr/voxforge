"""Gap G3, through real processes: kill -9 mid-job, relaunch, resume.

The spec's wording is "checkpoint after every pipeline stage; `kill -9`
mid-dub then relaunch resumes from the last completed stage", and §9 puts a
number on it: at most one stage of work lost. ADR-016 went further and
checkpoints per item, so what this asserts is stronger -- at most *one item*
of work is lost.

Everything here is real: a real subprocess, a real SIGKILL, the real store,
the real recovery pass. The only invented part is the job kind, because the
resume machinery is what is under test and an engine would only make it slow.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.maintenance import recover_abandoned
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore

pytestmark = pytest.mark.integration

HERE = Path(__file__).resolve().parent
WORKER_SCRIPT = HERE / "slow_job_worker.py"
ITEMS = 6


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "data"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


@pytest.fixture
def store(data_dir: Path) -> JobStore:
    settings = Settings(_env_file=None, data_dir=data_dir)
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return JobStore(engine)


def start_worker(data_dir: Path) -> subprocess.Popen[str]:
    """Spawn the slow worker and wait for it to say it is up."""
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, str(WORKER_SCRIPT)],
        env={**os.environ, "VOXFORGE_DATA_DIR": str(data_dir)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "ready", "worker did not start"
    return process


def wait_for_items(
    store: JobStore, job_id: str, count: int, timeout: float = 20
) -> int:
    """Block until the work stage has done at least ``count`` items."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = store.get(job_id)
        if job is not None and len(job.stages) > 1:
            done = job.stages[1].items_done
            if done >= count:
                return done
        time.sleep(0.05)
    pytest.fail(f"job never reached {count} item(s)")


def markers(data_dir: Path) -> list[str]:
    return sorted(path.name for path in (data_dir / "markers").glob("item-*"))


def work_done(data_dir: Path) -> list[str]:
    """Every item the worker actually performed, across all attempts.

    Append-only, so an item done twice appears twice. Counting *markers* would
    not show that -- redoing an item rewrites the same filename -- and the
    first version of this test asserted on markers and passed with resume
    switched off entirely.
    """
    log = data_dir / "work.log"
    if not log.is_file():
        return []
    return [line for line in log.read_text(encoding="utf-8").splitlines() if line]


def test_a_killed_worker_resumes_without_redoing_finished_work(
    data_dir: Path, store: JobStore
) -> None:
    """The whole of G3, in one test.

    A worker is killed with SIGKILL part-way through a six-item stage. It runs
    no cleanup code -- no atexit, no signal handler, nothing. A second worker
    then finishes the job, and the assertion that matters is that the total
    work done across both runs is six items and not more.
    """
    job_id = store.create(
        "slow", {"label": "resume"}, [StageSpec("prepare"), StageSpec("work", ITEMS)]
    )

    first = start_worker(data_dir)
    try:
        done_before = wait_for_items(store, job_id, 2)
        first.kill()  # SIGKILL on POSIX, TerminateProcess on Windows
        first.wait(timeout=10)
    finally:
        if first.poll() is None:  # pragma: no cover - only on an early failure
            first.kill()
        first.stdout and first.stdout.close()
        first.stderr and first.stderr.close()
        first.stdin and first.stdin.close()

    markers_before = markers(data_dir)
    assert len(markers_before) >= 2

    # The job is stranded: RUNNING, with a worker that no longer exists.
    stranded = store.get(job_id)
    assert stranded is not None
    assert stranded.state is JobState.RUNNING
    assert stranded.stages[1].state is StageState.RUNNING

    assert recover_abandoned(store.engine, is_alive=lambda _pid: False) == [job_id]

    requeued = store.get(job_id)
    assert requeued is not None
    assert requeued.state is JobState.QUEUED
    # The finished stage survives; the interrupted one goes back to PENDING
    # with its counter intact. That counter is what makes this a resume.
    assert requeued.stages[0].state is StageState.SUCCEEDED
    assert requeued.stages[1].state is StageState.PENDING
    assert requeued.stages[1].items_done == done_before

    second = start_worker(data_dir)
    try:
        second.wait(timeout=30)
    finally:
        if second.poll() is None:  # pragma: no cover
            second.kill()
        second.stdout and second.stdout.close()
        second.stderr and second.stderr.close()
        second.stdin and second.stdin.close()

    finished = store.get(job_id)
    assert finished is not None
    assert finished.state is JobState.SUCCEEDED, finished.error
    assert finished.stages[1].items_done == ITEMS

    assert len(markers(data_dir)) == ITEMS
    assert markers(data_dir)[: len(markers_before)] == markers_before

    # The claim that matters: the two runs between them performed six items,
    # not six plus whatever the first run had already finished.
    performed = work_done(data_dir)
    assert len(performed) == ITEMS, f"work was repeated after the kill: {performed}"
    assert sorted(performed) == sorted(set(performed)), (
        f"an item was performed twice: {performed}"
    )


def test_at_most_one_item_of_work_is_lost(data_dir: Path, store: JobStore) -> None:
    """Stronger than spec §9's "at most one stage".

    The marker for an item is written before its counter advances, so a crash
    between the two costs that item again -- one item, never a whole stage.
    This measures the gap directly rather than trusting the ordering.
    """
    job_id = store.create(
        "slow", {"label": "gap"}, [StageSpec("prepare"), StageSpec("work", ITEMS)]
    )

    worker = start_worker(data_dir)
    try:
        wait_for_items(store, job_id, 3)
        worker.kill()  # SIGKILL on POSIX, TerminateProcess on Windows
        worker.wait(timeout=10)
    finally:
        if worker.poll() is None:  # pragma: no cover
            worker.kill()
        for stream in (worker.stdout, worker.stderr, worker.stdin):
            stream and stream.close()

    job = store.get(job_id)
    assert job is not None
    recorded = job.stages[1].items_done
    on_disk = len(markers(data_dir))

    # The counter can lag the markers by one -- never lead them. Leading would
    # mean a recorded item whose work does not exist, which is the failure that
    # makes a resume skip real work.
    assert 0 <= on_disk - recorded <= 1, (
        f"{on_disk} marker(s) on disk against {recorded} recorded"
    )


def test_the_worker_recorded_its_progress_durably(
    data_dir: Path, store: JobStore
) -> None:
    """Progress survives the process that reported it.

    Committed per item rather than buffered until the stage ends -- a buffered
    counter would be exactly as useful as no counter after a SIGKILL.
    """
    job_id = store.create(
        "slow", {"label": "durable"}, [StageSpec("prepare"), StageSpec("work", ITEMS)]
    )

    worker = start_worker(data_dir)
    try:
        wait_for_items(store, job_id, 2)
        worker.kill()  # SIGKILL on POSIX, TerminateProcess on Windows
        worker.wait(timeout=10)
    finally:
        if worker.poll() is None:  # pragma: no cover
            worker.kill()
        for stream in (worker.stdout, worker.stderr, worker.stdin):
            stream and stream.close()

    # A brand-new store over the same file: nothing is being read from memory.
    reopened = JobStore(create_database_engine(data_dir / "voxforge.db"))
    events = reopened.events_after(job_id, limit=1000)
    progress = [
        json.loads(json.dumps(event.payload))
        for event in events
        if event.type == "stage.progress"
    ]

    assert progress, "no progress was committed before the kill"
    assert progress[-1]["items_done"] >= 2
