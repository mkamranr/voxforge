"""The dub job's transcribe and segment stages.

Where the transcript becomes subtitle segments. The assertions about what is
*not* done matter most: the dub does not file its transcript in the library,
and it does not report success on a file with no speech.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, StubTranslator, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore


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


class TestTranscribe:
    def test_runs_on_the_demuxed_audio_not_the_video(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
        media: StubMedia,
    ) -> None:
        submit(store, registry, video)
        run(store, registry, settings)

        assert len(asr.calls) == 1
        _source, demuxed = media.demuxed[0]
        assert asr.calls[0].audio_path == demuxed

    def test_asks_for_word_timestamps(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
    ) -> None:
        """Ask for per-word timings.

        Segment timings come from words. Without them the stage falls back to
        whole-segment granularity, which is far coarser than a dub needs.
        """
        submit(store, registry, video)
        run(store, registry, settings)

        assert asr.calls[0].word_timestamps is True

    def test_does_not_file_the_transcript_in_the_library(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
    ) -> None:
        """A dub's transcript is an intermediate the dub owns.

        Persisting it would put a row in the transcript library for every dub,
        which is not what that library is for.
        """
        submit(store, registry, video)
        run(store, registry, settings)

        assert asr.calls[0].persist is False

    def test_a_forced_source_language_is_passed_through(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
    ) -> None:
        submit(store, registry, video, source_language="fr")
        run(store, registry, settings)

        assert asr.calls[0].language == "fr"

    def test_language_is_detected_when_not_forced(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
    ) -> None:
        submit(store, registry, video)
        run(store, registry, settings)

        assert asr.calls[0].language is None


class TestSegment:
    def test_produces_subtitle_segments(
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
        segments = job.result["segments"]  # type: ignore[index]
        # source_text, not text: by the time the job finishes, `text` is the
        # translation. What this test is about is where the segments split.
        assert [s["source_text"] for s in segments] == [
            "The first sentence ends here.",
            "The second one starts now.",
        ]

    def test_each_segment_carries_its_wrapped_lines(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
    ) -> None:
        """Carry the wrapped lines.

        The UI renders lines, not a blob. Wrapping once here keeps every
        consumer showing the same break.
        """
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        for segment in job.result["segments"]:  # type: ignore[index]
            assert isinstance(segment["lines"], list)
            assert segment["lines"]

    def test_each_segment_carries_its_violations(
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
        for segment in job.result["segments"]:  # type: ignore[index]
            assert "violations" in segment

    def test_each_segment_carries_a_speaker(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
    ) -> None:
        """ADR-019: the field exists from M5 so M6 need not migrate."""
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        for segment in job.result["segments"]:  # type: ignore[index]
            assert segment["speaker"]

    def test_a_video_with_no_speech_fails_with_an_actionable_message(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        video: Path,
        asr: StubTranscription,
    ) -> None:
        """Unlike M3, silence is a failure here.

        Transcribing silence correctly yields an empty transcript, which is a
        result. Dubbing silence yields the original video back, which is not a
        dub -- so the job says so rather than reporting success.
        """
        asr.segments = []

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "no speech" in (job.error or "").lower()
