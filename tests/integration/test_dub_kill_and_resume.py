"""Gap G3 for dubbing: kill the worker inside stage 7, relaunch, resume.

The M6 plan's row: "kill -9 inside stage 7 loses one segment, not the render".
Stage 7 has no stage address. Its checkpoint is one content-named file per
line, so this is the test that those files are written before the counter
moves and are found again by the next attempt.

``Popen.kill`` rather than ``os.kill(pid, SIGKILL)``: it is SIGKILL on POSIX
and TerminateProcess on Windows, and neither runs any cleanup in the child,
which is the property under test.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.maintenance import recover_abandoned
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore

pytestmark = pytest.mark.integration

WORKER = Path(__file__).resolve().parent / "slow_dub_worker.py"
SYNTHESIZE = dub.STAGE_NAMES.index("synthesize")
DIARIZE = dub.STAGE_NAMES.index("diarize")


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def store(data_dir: Path) -> JobStore:
    settings = Settings(_env_file=None, data_dir=data_dir)
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return JobStore(engine)


def _start(data_dir: Path, **env: str) -> subprocess.Popen[str]:
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, str(WORKER)],
        env={**os.environ, "VOXFORGE_DATA_DIR": str(data_dir), **env},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "ready", "worker did not start"
    return process


def _close(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:  # pragma: no cover - only on an early failure
        process.kill()
        process.wait(timeout=10)
    for stream in (process.stdout, process.stderr, process.stdin):
        if stream is not None:
            stream.close()


def _lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def _queue(store: JobStore, tmp_path: Path, speakers: int | str = 1) -> tuple[str, str]:
    source = tmp_path / "talk.mp4"
    source.write_bytes(b"\0" * 256)
    with session_scope(store.engine) as session:
        profile = VoiceProfile(
            name="Narrator",
            engine_id="piper",
            engine_voice_id="en_US-lessac-medium",
            consent_class=ConsentClass.LICENSED,
            consent_reference="Blizzard Challenge 2011 corpus",
        )
        session.add(profile)
        session.flush()
        profile_id = profile.id
    dub_id, job_id = start_dub(
        store.engine,
        store,
        DubOrder(
            source=source,
            target_language="en",
            voice_profile_id=profile_id,
            speakers=speakers,
        ),
    )
    return dub_id, job_id


def _wait_for_renders(store: JobStore, job_id: str, count: int) -> int:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = store.get(job_id)
        if job is not None and job.stages[SYNTHESIZE].items_done >= count:
            return job.stages[SYNTHESIZE].items_done
        time.sleep(0.05)
    pytest.fail(f"stage 7 never reached {count} line(s)")


def test_a_kill_inside_stage_7_costs_at_most_one_line(
    tmp_path: Path, data_dir: Path, store: JobStore
) -> None:
    dub_id, job_id = _queue(store, tmp_path)

    first = _start(data_dir)
    try:
        done_before = _wait_for_renders(store, job_id, 2)
        first.kill()
        first.wait(timeout=10)
    finally:
        _close(first)

    stranded = store.get(job_id)
    assert stranded is not None
    assert stranded.state is JobState.RUNNING
    assert stranded.stages[SYNTHESIZE].state is StageState.RUNNING

    assert recover_abandoned(store.engine, is_alive=lambda _pid: False) == [job_id]
    requeued = store.get(job_id)
    assert requeued is not None
    # Everything before stage 7 survives as done, and stage 7 keeps its count.
    assert all(s.state is StageState.SUCCEEDED for s in requeued.stages[:SYNTHESIZE])
    assert requeued.stages[SYNTHESIZE].items_done >= done_before

    second = _start(data_dir)
    try:
        second.wait(timeout=120)
    finally:
        _close(second)

    finished = store.get(job_id)
    assert finished is not None
    assert finished.state is JobState.SUCCEEDED, finished.error
    # The project row, not the job result: a result over the ledger's size
    # bound is stored truncated, and a dub's result carries every line.
    with session_scope(store.engine) as session:
        project = session.get(Dub, dub_id)
        assert project is not None
        output = project.output_path
        line_count = len(project.segments)
    assert output is not None
    assert Path(output).is_file()

    # The measurements that matter. Transcription ran once, not again on the
    # resume. Every line was rendered, and at most one of them twice: the one
    # in flight when the worker died.
    assert len(_lines(data_dir / "asr.log")) == 1
    renders = _lines(data_dir / "renders.log")
    distinct = set(renders)
    assert len(distinct) == line_count
    assert len(renders) - len(distinct) <= 1, f"lines re-rendered: {renders}"


def test_a_kill_inside_diarize_resumes_at_diarize(
    tmp_path: Path, data_dir: Path, store: JobStore
) -> None:
    """M8: G3 holds for the new stage. Transcription is not paid for twice."""
    dub_id, job_id = _queue(store, tmp_path, speakers="auto")

    first = _start(data_dir, VOXFORGE_DIARIZE_SLEEP="60")
    try:
        deadline = time.monotonic() + 60
        while not _lines(data_dir / "diarize.log"):
            if time.monotonic() > deadline:
                pytest.fail("the diarizer was never called")
            time.sleep(0.05)
        first.kill()
        first.wait(timeout=10)
    finally:
        _close(first)

    assert recover_abandoned(store.engine, is_alive=lambda _pid: False) == [job_id]
    requeued = store.get(job_id)
    assert requeued is not None
    assert all(s.state is StageState.SUCCEEDED for s in requeued.stages[:DIARIZE])
    assert requeued.stages[DIARIZE].state is not StageState.SUCCEEDED

    second = _start(data_dir)
    try:
        second.wait(timeout=120)
    finally:
        _close(second)

    finished = store.get(job_id)
    assert finished is not None
    assert finished.state is JobState.SUCCEEDED, finished.error
    assert len(_lines(data_dir / "asr.log")) == 1, "transcription ran again"
    assert len(_lines(data_dir / "diarize.log")) == 2
    with session_scope(store.engine) as session:
        project = session.get(Dub, dub_id)
        assert project is not None
        speakers = {segment.speaker for segment in project.segments}
    assert speakers == {"speaker-1", "speaker-2"}
