"""The dub job's first two stages: ingest and demux.

Backed by stubs rather than a real ffmpeg. What is under test is the staging --
what is refused, how early, and what a resume skips -- and none of that needs a
binary to answer. The command lines themselves are tested in
test_media_ffmpeg.py.

Stage 1 exists to fail fast, so most of these assert that something did *not*
happen: no demux after a bad ingest, no probe of a file that is not there.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dub_support import (
    VIDEO,
    StubMedia,
    StubTranscription,
    StubTranslator,
    run,
    submit,
)
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.probe import MediaProbe, UnsupportedMedia
from voxforge_core.media.tools import FfmpegUnavailable


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


@pytest.fixture
def media() -> StubMedia:
    return StubMedia()


@pytest.fixture
def asr() -> StubTranscription:
    return StubTranscription()


@pytest.fixture
def registry(media: StubMedia, asr: StubTranscription, db: DbEngine) -> JobRegistry:
    built = JobRegistry()
    built.register(
        dub.definition(
            dub.DubServices(
                media=media,  # type: ignore[arg-type]
                transcription=asr,  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(),
            )
        )
    )
    return built


@pytest.fixture
def store(db: DbEngine) -> JobStore:
    return JobStore(db)


class TestTheHappyPath:
    def test_runs_ingest_then_demux(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
    ) -> None:
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        assert [stage.name for stage in job.stages] == [
            "ingest",
            "demux",
            "separate",
            "transcribe",
            "diarize",
            "segment",
            "translate",
            "synthesize",
            "fit",
            "mux",
        ]

    def test_records_what_the_container_holds(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
    ) -> None:
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.result is not None
        assert job.result["duration_seconds"] == 600.0
        assert job.result["has_video"] is True

    def test_demuxes_to_a_wav_that_exists_afterwards(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        submit(store, registry, video)
        run(store, registry, settings)

        assert len(media.demuxed) == 1
        _source, destination = media.demuxed[0]
        assert destination.suffix == ".wav"
        assert destination.is_file()


class TestFailingFast:
    def test_a_file_with_no_audio_fails_in_ingest(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        media.probe_result = MediaProbe(duration_s=600.0, audio=(), video=(VIDEO,))

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")

    def test_nothing_is_demuxed_after_a_failed_ingest(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        """The point of stage 1: no expensive work after a knowable refusal."""
        media.probe_result = MediaProbe(duration_s=600.0, audio=(), video=())

        submit(store, registry, video)
        run(store, registry, settings)

        assert media.demuxed == []

    def test_a_missing_source_file_never_reaches_ffprobe(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        tmp_path: Path,
        media: StubMedia,
    ) -> None:
        job_id = submit(store, registry, tmp_path / "gone.mp4")
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert media.probed == []

    def test_an_absent_ffmpeg_is_reported_in_ingest(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        """ADR-021: the binary's absence surfaces in the first second."""
        media.probe_error = FfmpegUnavailable("ffmpeg and ffprobe were not found")

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "not found" in (job.error or "")

    def test_an_unreadable_container_fails_with_its_own_message(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        media.probe_error = UnsupportedMedia("clip.mp4 could not be read")

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "could not be read" in (job.error or "")


class TestResume:
    def test_a_second_identical_job_reuses_the_demuxed_audio(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        media: StubMedia,
    ) -> None:
        """Content-addressed scratch: the same source demuxes once.

        This is the mechanism M7's incremental re-dub is built on, so it earns
        a test now rather than when it becomes load-bearing.
        """
        submit(store, registry, video)
        run(store, registry, settings)
        first = list(media.demuxed)

        submit(store, registry, video)
        run(store, registry, settings)

        assert media.demuxed == first, "the second job re-demuxed identical input"


class CoveringTranslator(StubTranslator):
    """A translator that, like the real one, can answer at stage 1."""

    def __init__(self, reason: str | None) -> None:
        """Answer every coverage question with ``reason``."""
        super().__init__()
        self.reason = reason
        self.asked: list[tuple[str | None, str]] = []

    def covers(self, source: str | None, target: str) -> str | None:
        self.asked.append((source, target))
        return self.reason


class TestTranslationCoverage:
    def _registry(
        self, media: StubMedia, asr: StubTranscription, db: DbEngine, t: StubTranslator
    ) -> JobRegistry:
        built = JobRegistry()
        built.register(
            dub.definition(
                dub.DubServices(
                    media=media,  # type: ignore[arg-type]
                    transcription=asr,  # type: ignore[arg-type]
                    db=db,
                    translator=t,
                )
            )
        )
        return built

    def test_an_uncovered_direction_fails_in_ingest_before_any_demux(
        self,
        store: JobStore,
        settings: Settings,
        video: Path,
        media: StubMedia,
        asr: StubTranscription,
        db: DbEngine,
    ) -> None:
        translator = CoveringTranslator("the en-de translation model is not installed")
        registry = self._registry(media, asr, db, translator)

        job_id = submit(store, registry, video, source_language="en")
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert "en-de" in (job.error or "")
        assert media.demuxed == []
        assert translator.asked == [("en", "de")]

    def test_a_covered_direction_passes_ingest(
        self,
        store: JobStore,
        settings: Settings,
        video: Path,
        media: StubMedia,
        asr: StubTranscription,
        db: DbEngine,
    ) -> None:
        translator = CoveringTranslator(None)
        registry = self._registry(media, asr, db, translator)

        submit(store, registry, video)
        run(store, registry, settings)

        assert media.demuxed, "ingest refused a direction that was covered"
        assert translator.asked == [(None, "de")]
