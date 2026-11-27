"""The dub job's stage 3: separation, off by default and refused early when absent."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, StubTranslator, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore


@dataclass
class StubSeparator:
    """Writes two placeholder stems and remembers what it was asked."""

    reason: str | None = None
    calls: list[tuple[Path, float]] = field(default_factory=list)

    def problem(self) -> str | None:
        return self.reason

    def separate(
        self, audio: Path, vocals: Path, bed: Path, *, duration_s: float
    ) -> None:
        self.calls.append((audio, duration_s))
        for path in (vocals, bed):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"RIFF" + b"\0" * 64)


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


def _setup(
    db: DbEngine, separator: StubSeparator | None
) -> tuple[JobStore, JobRegistry, StubMedia, StubTranscription]:
    media, asr = StubMedia(), StubTranscription()
    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=media,  # type: ignore[arg-type]
                transcription=asr,  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(),
                separator=separator,  # type: ignore[arg-type]
            )
        )
    )
    return JobStore(db), registry, media, asr


class TestOff:
    def test_is_the_default_and_never_touches_the_separator(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        separator = StubSeparator()
        store, registry, _media, asr = _setup(db, separator)

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        assert job.result["separated"] is False  # type: ignore[index]
        assert separator.calls == []
        assert asr.calls[0].audio_path.name == "audio.wav"

    def test_needs_no_separator_at_all(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry, _media, _asr = _setup(db, None)

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error


class TestOn:
    def test_transcribes_the_vocals_stem(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        separator = StubSeparator()
        store, registry, media, asr = _setup(db, separator)

        job_id = submit(store, registry, video, separate=True)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        assert job.result["separated"] is True  # type: ignore[index]
        assert Path(job.result["bed_path"]).name == "bed.wav"  # type: ignore[index]
        assert asr.calls[0].audio_path.name == "vocals-asr.wav"
        assert separator.calls[0][1] == 600.0, "the probed duration sizes the timeout"
        # Stage 2's 16 kHz copy, the model-rate copy, and the stem resampled
        # for ASR.
        assert [dst.name for _src, dst in media.demuxed] == [
            "audio.wav",
            "mix.wav",
            "vocals-asr.wav",
        ]

    def test_the_model_rate_copy_is_deleted_after_separating(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry, media, _asr = _setup(db, StubSeparator())

        submit(store, registry, video, separate=True)
        run(store, registry, settings)

        mixture = next(dst for _src, dst in media.demuxed if dst.name == "mix.wav")
        assert not mixture.exists()

    def test_a_second_dub_of_the_same_file_reuses_the_stems(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        separator = StubSeparator()
        store, registry, _media, _asr = _setup(db, separator)

        submit(store, registry, video, separate=True)
        run(store, registry, settings)
        submit(store, registry, video, separate=True, target_language="fr")
        run(store, registry, settings)

        assert len(separator.calls) == 1


class TestRefusedEarly:
    @pytest.mark.parametrize(
        ("separator", "expected"),
        [
            (None, "no separation engine is available"),
            (
                StubSeparator(reason="the separation engine is not running"),
                "not running",
            ),
        ],
    )
    def test_in_ingest_before_any_demux(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        separator: StubSeparator | None,
        expected: str,
    ) -> None:
        store, registry, media, asr = _setup(db, separator)

        job_id = submit(store, registry, video, separate=True)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert expected in (job.error or "")
        assert media.demuxed == []
        assert asr.calls == []
