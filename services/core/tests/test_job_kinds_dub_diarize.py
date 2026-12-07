"""The dub job's stage 5: diarize, on by default and skipped for one speaker."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, StubTranslator, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.dubbing.speakers import Turn
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore

WORDS = [
    "The",
    "first",
    "sentence",
    "ends",
    "here.",
    "The",
    "second",
    "one",
    "starts",
    "now.",
]
#: Each word lasts this long, so each sentence lasts 3 s: over the 2 s floor
#: under which a speaker is folded away.
PER_WORD = 0.6


def _transcription() -> StubTranscription:
    return StubTranscription(
        segments=[
            {
                "index": 0,
                "start": 0.0,
                "end": PER_WORD * len(WORDS),
                "text": " ".join(WORDS),
                "words": [
                    {"text": w, "start": PER_WORD * i, "end": PER_WORD * (i + 1)}
                    for i, w in enumerate(WORDS)
                ],
            }
        ]
    )


@dataclass
class StubDiarizer:
    """Returns fixed turns with arbitrary cluster numbers, and records calls."""

    turns: list[Turn] = field(
        default_factory=lambda: [Turn(0.0, 3.0, "7"), Turn(3.0, 6.0, "2")]
    )
    reason: str | None = None
    calls: list[tuple[Path, float, int | None]] = field(default_factory=list)

    def problem(self) -> str | None:
        return self.reason

    def diarize(
        self, audio: Path, *, duration_s: float, speakers: int | None
    ) -> list[Turn]:
        self.calls.append((audio, duration_s, speakers))
        return list(self.turns)


@dataclass
class StubSeparator:
    """Writes placeholder stems, so the diarizer can be shown the vocals."""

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


def _setup(db: DbEngine, diarizer: StubDiarizer | None) -> tuple[JobStore, JobRegistry]:
    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=StubMedia(),  # type: ignore[arg-type]
                transcription=_transcription(),  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(),
                separator=StubSeparator(),  # type: ignore[arg-type]
                diarizer=diarizer,  # type: ignore[arg-type]
            )
        )
    )
    return JobStore(db), registry


def _finish(
    store: JobStore, registry: JobRegistry, settings: Settings, job_id: str
) -> list[tuple[str, str]]:
    """Run the dub and return each line's source text and speaker."""
    run(store, registry, settings)
    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    rows = job.result["segments"]  # type: ignore[index]
    return [(row["source_text"], row["speaker"]) for row in rows]


class TestAutomatic:
    def test_is_the_default_and_labels_by_first_appearance(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        diarizer = StubDiarizer()
        store, registry = _setup(db, diarizer)

        lines = _finish(
            store, registry, settings, submit(store, registry, video, speakers="auto")
        )

        assert lines == [
            ("The first sentence ends here.", "speaker-1"),
            ("The second one starts now.", "speaker-2"),
        ]
        audio, duration, speakers = diarizer.calls[0]
        assert (audio.name, duration, speakers) == ("audio.wav", 600.0, None)

    def test_a_change_mid_sentence_splits_the_line(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        # The change lands after "sentence"; both turns stay over the floor.
        diarizer = StubDiarizer(
            turns=[Turn(0.0, 1.8, "0"), Turn(1.8, 6.0, "1"), Turn(6.0, 8.0, "0")]
        )
        store, registry = _setup(db, diarizer)

        lines = _finish(
            store, registry, settings, submit(store, registry, video, speakers="auto")
        )

        assert lines == [
            ("The first sentence", "speaker-1"),
            ("ends here.", "speaker-2"),
            ("The second one starts now.", "speaker-2"),
        ]

    def test_an_exact_count_reaches_the_diarizer(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        diarizer = StubDiarizer()
        store, registry = _setup(db, diarizer)

        _finish(store, registry, settings, submit(store, registry, video, speakers=2))

        assert diarizer.calls[0][2] == 2

    def test_the_vocals_stem_is_preferred_when_separated(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        diarizer = StubDiarizer()
        store, registry = _setup(db, diarizer)

        job_id = submit(store, registry, video, speakers="auto", separate=True)
        _finish(store, registry, settings, job_id)

        assert diarizer.calls[0][0].name == "vocals-asr.wav"


class TestOneSpeaker:
    def test_never_calls_the_diarizer(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        diarizer = StubDiarizer()
        store, registry = _setup(db, diarizer)

        lines = _finish(
            store, registry, settings, submit(store, registry, video, speakers=1)
        )

        assert diarizer.calls == []
        assert {speaker for _, speaker in lines} == {"speaker-1"}

    def test_needs_no_diarizer_at_all(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry = _setup(db, None)
        _finish(store, registry, settings, submit(store, registry, video, speakers=1))


class TestRefusedEarly:
    @pytest.mark.parametrize(
        ("diarizer", "message"),
        [
            (None, "speaker detection is not available"),
            (StubDiarizer(reason="models are not installed"), "not installed"),
        ],
    )
    def test_a_missing_diarizer_fails_at_ingest(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        diarizer: StubDiarizer | None,
        message: str,
    ) -> None:
        store, registry = _setup(db, diarizer)
        job_id = submit(store, registry, video, speakers="auto")
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert message in (job.error or "")

    @pytest.mark.parametrize("bad", [0, 21, "two", 2.5, True])
    def test_a_malformed_count_fails_at_ingest(
        self, db: DbEngine, settings: Settings, video: Path, bad: object
    ) -> None:
        store, registry = _setup(db, StubDiarizer())
        job_id = submit(store, registry, video, speakers=bad)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert "speakers must be" in (job.error or "")
