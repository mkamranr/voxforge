"""The dub job's stage 9: the voice track, the mix, and what is written.

The stub ffmpeg copies the voice track to the export path instead of muxing.
That is enough to check the track itself: its length, where lines sit, and
whether it carries the watermark. Those are the claims spec §6.2 makes about
the file, and they hold whatever the container is.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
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

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import read_wav
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.probe import MediaProbe
from voxforge_core.synthesis import SynthesisService

#: Short, so each test writes a few hundred kilobytes of track, not 50 MB.
DURATION_S = 8.0


@dataclass
class StubSeparator:
    def problem(self) -> str | None:
        return None

    def separate(
        self, audio: Path, vocals: Path, bed: Path, *, duration_s: float
    ) -> None:
        for path in (vocals, bed):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"RIFF" + b"\0" * 64)


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


def _setup(
    db: DbEngine, service: SynthesisService, *, has_video: bool = True
) -> tuple[JobStore, JobRegistry, StubMedia]:
    media = StubMedia(
        probe_result=MediaProbe(
            duration_s=DURATION_S,
            audio=(AUDIO,),
            video=(VIDEO,) if has_video else (),
        )
    )
    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=media,  # type: ignore[arg-type]
                transcription=StubTranscription(),  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(prefix="EN:"),
                synthesis=Counting(service),  # type: ignore[arg-type]
                separator=StubSeparator(),  # type: ignore[arg-type]
            )
        )
    )
    return JobStore(db), registry, media


def _dub(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    video: Path,
    profile: str,
    **extra: object,
) -> dict[str, object]:
    job_id = submit(
        store,
        registry,
        video,
        target_language="en",
        voice_profile_id=profile,
        **extra,
    )
    run(store, registry, settings)
    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    assert job.result is not None
    return dict(job.result)


class TestTheExport:
    def test_is_named_for_the_source_and_language_under_exports(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, _media = _setup(db, service)

        result = _dub(store, registry, settings, video, profile)

        output = Path(str(result["output_path"]))
        assert output.is_file()
        assert output.name == "clip.en.mp4"
        assert output.parent.parent == settings.data_dir / "exports"

    def test_the_voice_track_spans_the_source_and_carries_the_mark(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service)

        _dub(store, registry, settings, video, profile)

        track = read_wav(Path(str(media.muxed[0]["destination"])))
        assert track.sample_rate == 44_100
        assert track.duration_seconds >= DURATION_S
        assert watermark.detect(track).detected

    def test_a_provenance_manifest_sits_beside_it(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, _media = _setup(db, service)

        result = _dub(store, registry, settings, video, profile)

        manifest = json.loads(
            Path(str(result["manifest_path"])).read_text(encoding="utf-8")
        )
        assert manifest["watermark"]["present"] is True
        assert manifest["consent"]["class"] == "licensed"
        assert manifest["generator"]["engine"] == "piper"

    def test_is_recorded_on_the_project(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        with session_scope(db) as session:
            project = Dub(
                source_path=str(video), source_label="clip.mp4", target_language="en"
            )
            session.add(project)
            session.flush()
            dub_id = project.id
        store, registry, _media = _setup(db, service)

        result = _dub(store, registry, settings, video, profile, dub_id=dub_id)

        with session_scope(db) as session:
            row = session.get(Dub, dub_id)
            assert row is not None
            assert row.output_path == result["output_path"]
        assert dub_id in str(result["output_path"])

    def test_an_audio_only_source_becomes_m4a(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service, has_video=False)

        result = _dub(store, registry, settings, video, profile)

        assert str(result["output_path"]).endswith("clip.en.m4a")
        assert media.muxed[0]["has_video"] is False


class TestTheMix:
    def test_without_separation_the_voice_replaces_the_original(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service)

        _dub(store, registry, settings, video, profile)

        assert media.muxed[0]["bed"] is None

    def test_with_separation_the_bed_goes_under_at_its_level(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service)

        _dub(store, registry, settings, video, profile, separate=True, bed_level=0.6)

        bed = media.muxed[0]["bed"]
        assert isinstance(bed, Path)
        assert bed.name == "bed.wav"
        assert media.muxed[0]["bed_level"] == 0.6


class TestTheWatermark:
    def test_can_be_disabled_with_a_reason_which_is_recorded(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service)

        result = _dub(
            store,
            registry,
            settings,
            video,
            profile,
            watermark=False,
            watermark_disabled_reason="broadcast master, marked downstream",
        )

        manifest = json.loads(
            Path(str(result["manifest_path"])).read_text(encoding="utf-8")
        )
        assert manifest["watermark"] == {
            "present": False,
            "scheme": None,
            "disabled_reason": "broadcast master, marked downstream",
        }
        track = read_wav(Path(str(media.muxed[0]["destination"])))
        assert not watermark.detect(track).detected

    def test_cannot_be_disabled_silently(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        service: SynthesisService,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, service)

        job_id = submit(
            store,
            registry,
            video,
            target_language="en",
            voice_profile_id=profile,
            watermark=False,
        )
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert "§6.2" in (job.error or "")
        assert media.demuxed == []


def test_a_subtitles_only_dub_writes_no_file(
    db: DbEngine, settings: Settings, video: Path, service: SynthesisService
) -> None:
    store, registry, media = _setup(db, service)

    job_id = submit(store, registry, video, target_language="en")
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    assert job.result is not None
    assert job.result["output_path"] is None
    assert media.muxed == []
