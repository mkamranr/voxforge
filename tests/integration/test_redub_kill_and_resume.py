"""ADR-023's crash promise: kill a re-dub mid-patch, relaunch, and the track is right.

The M7 plan's row: "kill -9 inside redub leaves a consistent track, and
resume finishes it". The worker is killed after the patch stage has left its
marker and written garbage over the rebuilt line, before any address was
recorded. After recovery and a second worker, the track must be byte-for-byte
what building it from scratch gives, and the line must be on it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.timeline import Line, layout, write_timeline
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.kinds.dub.queueing import REDUB_KIND
from voxforge_core.jobs.kinds.dub.review import edit_line, requeue
from voxforge_core.jobs.maintenance import recover_abandoned
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.ffmpeg import DUB_SAMPLE_RATE_HZ

pytestmark = pytest.mark.integration

WORKER = Path(__file__).resolve().parent / "slow_redub_worker.py"
EDITED = 2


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


def _run(data_dir: Path, mode: str) -> subprocess.Popen[str]:
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, str(WORKER), mode],
        env={**os.environ, "VOXFORGE_DATA_DIR": str(data_dir)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "ready", "worker did not start"
    return process


def _finish(process: subprocess.Popen[str]) -> None:
    try:
        _out, err = process.communicate(timeout=120)
    finally:
        if process.poll() is None:  # pragma: no cover - only on a hang
            process.kill()
            process.wait(timeout=10)
    assert process.returncode == 0, err


def _queue_dub(store: JobStore, tmp_path: Path) -> str:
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
    dub_id, _job_id = start_dub(
        store.engine,
        store,
        DubOrder(
            source=source, target_language="en", voice_profile_id=profile_id, speakers=1
        ),
    )
    return dub_id


def _project(store: JobStore, dub_id: str) -> Dub:
    with session_scope(store.engine) as session:
        row = session.get(Dub, dub_id)
        assert row is not None
        _ = list(row.segments)
        session.expunge_all()
        return row


def _fresh(project: Dub, destination: Path) -> bytes:
    lines = [
        Line(
            s.index,
            Path(str(s.fitted_path)),
            s.start_seconds,
            int(s.placed_frames or 0),
        )
        for s in project.segments
        if s.fitted_path
    ]
    slots = layout(lines, DUB_SAMPLE_RATE_HZ)
    write_timeline(
        destination,
        slots,
        total_s=float(project.duration_seconds or 0),
        sample_rate=DUB_SAMPLE_RATE_HZ,
        mark=bool(project.watermark),
    )
    return destination.read_bytes()


def test_a_kill_inside_the_patch_leaves_a_track_the_next_redub_repairs(
    tmp_path: Path, data_dir: Path, store: JobStore
) -> None:
    dub_id = _queue_dub(store, tmp_path)
    _finish(_run(data_dir, "drain"))
    before = _project(store, dub_id)
    assert before.track_path is not None
    version = int(before.track_version or 0)

    edit_line(store.engine, dub_id, EDITED, adapted_text="A longer line, said slowly.")
    job_id = requeue(store.engine, store, dub_id)
    assert job_id is not None

    dying = _run(data_dir, "die-in-patch")
    try:
        assert dying.stdout is not None
        assert dying.stdout.readline().strip() == "patching"
        dying.kill()
        dying.wait(timeout=10)
    finally:
        for stream in (dying.stdout, dying.stderr, dying.stdin):
            if stream is not None:
                stream.close()

    track = Path(before.track_path)
    marker = track.with_name(f"{track.name}.patching")
    assert marker.is_file(), "the patch left no marker"
    stranded = _project(store, dub_id)
    # Nothing was recorded: the version did not move past a damaged track.
    assert int(stranded.track_version or 0) == version

    assert job_id in recover_abandoned(store.engine, is_alive=lambda _pid: False)
    _finish(_run(data_dir, "drain"))

    redub = store.get(job_id)
    assert redub is not None
    assert redub.kind == REDUB_KIND
    assert redub.state is JobState.SUCCEEDED, redub.error
    assert not marker.exists()

    after = _project(store, dub_id)
    assert int(after.track_version or 0) == version + 1
    edited = next(s for s in after.segments if s.index == EDITED)
    assert edited.speech_address is not None
    assert track.read_bytes() == _fresh(after, tmp_path / "fresh.wav")
    assert not after.export_stale, "the export after the repair did not run"
