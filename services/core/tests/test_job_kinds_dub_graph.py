"""A full dub leaves behind what a re-dub needs (ADR-023).

Every line's addresses, its fitted audio, where it sits on the track, and
the track itself, kept per project. Without these the first ``redub`` of
every project would be a full rebuild.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest
from dub_support import (
    AUDIO,
    VIDEO,
    Counting,
    StubMedia,
    StubTranscription,
    StubTranslator,
    run,
    submit,
)
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio.watermark import HOP_SAMPLES
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.dubbing.store import save_segments
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.probe import MediaProbe
from voxforge_core.synthesis import SynthesisService

DURATION_S = 8.0


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


@pytest.fixture
def project(db: DbEngine, video: Path) -> str:
    with session_scope(db) as session:
        row = Dub(source_path=str(video), source_label="clip.mp4", target_language="en")
        session.add(row)
        session.flush()
        return row.id


def _dub(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    video: Path,
    profile: str,
    project: str,
) -> Counting:
    counting = Counting(service)
    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=StubMedia(  # type: ignore[arg-type]
                    probe_result=MediaProbe(
                        duration_s=DURATION_S, audio=(AUDIO,), video=(VIDEO,)
                    )
                ),
                transcription=StubTranscription(),  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(prefix="EN:"),
                synthesis=counting,  # type: ignore[arg-type]
            )
        )
    )
    store = JobStore(db)
    job_id = submit(
        store,
        registry,
        video,
        target_language="en",
        voice_profile_id=profile,
        dub_id=project,
    )
    run(store, registry, settings)
    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    return counting


def test_every_voiced_line_stores_its_graph_and_its_place(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    video: Path,
    profile: str,
    project: str,
) -> None:
    _dub(db, settings, service, video, profile, project)

    with session_scope(db) as session:
        row = session.get(Dub, project)
        assert row is not None
        segments = list(row.segments)
        assert segments
        for segment in segments:
            assert segment.translation_address
            assert segment.speech_address
            assert segment.fit_address
            assert segment.fitted_path and Path(segment.fitted_path).is_file()
            assert segment.placed_frame is not None
            assert segment.placed_frame % HOP_SAMPLES == 0
            assert segment.placed_frames
        # Lines never overlap on the track.
        spans = sorted(
            (s.placed_frame or 0, (s.placed_frame or 0) + (s.placed_frames or 0))
            for s in segments
        )
        assert all(a[1] <= b[0] for a, b in pairwise(spans))


def test_the_track_is_kept_with_what_a_redub_needs_to_mux_it(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    video: Path,
    profile: str,
    project: str,
) -> None:
    _dub(db, settings, service, video, profile, project)

    with session_scope(db) as session:
        row = session.get(Dub, project)
        assert row is not None
        assert row.track_path is not None
        track = Path(row.track_path)
        assert track.is_file()
        assert track.parent == settings.data_dir / "dubs" / project
        assert row.track_version == 1
        assert row.watermark is True
        assert row.has_video is True
        assert row.export_stale is False


def test_a_second_run_renders_nothing_it_already_has(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    video: Path,
    profile: str,
    project: str,
) -> None:
    first = _dub(db, settings, service, video, profile, project)
    assert first.spoken

    second = _dub(db, settings, service, video, profile, project)

    assert second.spoken == []


def test_a_relabelled_speaker_survives_a_rerun(db: DbEngine, project: str) -> None:
    row = {"index": 0, "start_s": 0.0, "end_s": 1.0, "text": "Hello."}
    save_segments(db, project, [{**row, "speaker": "speaker-1"}], "de")
    with session_scope(db) as session:
        stored = session.get(Dub, project)
        assert stored is not None
        stored.segments[0].speaker = "narrator"

    save_segments(db, project, [{**row, "speaker": "speaker-1"}], "de")

    with session_scope(db) as session:
        stored = session.get(Dub, project)
        assert stored is not None
        assert stored.segments[0].speaker == "narrator"
