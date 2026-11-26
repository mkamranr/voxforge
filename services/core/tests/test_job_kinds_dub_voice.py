"""The dub job's stages 7 and 8: speak each line, then fit it into its shot.

Synthesis is the real service over the fake TTS engine, so the voice profile,
catalog lookup and model check are the production ones. Only ffmpeg is a stub,
and it records the speed each line was asked to play at.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, StubTranslator, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio.wav import AudioBuffer
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.synthesis import SynthesisPlan, SynthesisRequest, SynthesisService


@dataclass
class Counting:
    """The real service, with a record of every line it was asked to speak."""

    inner: SynthesisService
    spoken: list[str] = field(default_factory=list)

    def prepare(self, request: SynthesisRequest) -> SynthesisPlan:
        return self.inner.prepare(request)

    def render_one(self, plan: SynthesisPlan, text: str) -> AudioBuffer:
        self.spoken.append(text)
        return self.inner.render_one(plan, text)


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


@pytest.fixture
def synthesis(service: SynthesisService) -> Counting:
    return Counting(service)


def _setup(
    db: DbEngine, synthesis: Counting | None
) -> tuple[JobStore, JobRegistry, StubMedia]:
    media = StubMedia()
    registry = JobRegistry()
    registry.register(
        dub.definition(
            dub.DubServices(
                media=media,  # type: ignore[arg-type]
                transcription=StubTranscription(),  # type: ignore[arg-type]
                db=db,
                translator=StubTranslator(prefix="EN:"),
                synthesis=synthesis,  # type: ignore[arg-type]
            )
        )
    )
    return JobStore(db), registry, media


def _result(store: JobStore, job_id: str) -> dict[str, object]:
    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    assert job.result is not None
    return dict(job.result)


def _segments(result: dict[str, object]) -> list[dict[str, object]]:
    rows = result["segments"]
    assert isinstance(rows, list)
    return rows


class TestWithoutAVoice:
    def test_the_dub_is_subtitles_only_and_nothing_is_spoken(
        self, db: DbEngine, settings: Settings, video: Path, synthesis: Counting
    ) -> None:
        store, registry, media = _setup(db, synthesis)

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        result = _result(store, job_id)
        assert result["voiced"] is False
        assert result["fitted"] is False
        assert synthesis.spoken == []
        assert media.retimed == []

    def test_needs_no_speech_engine(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry, _media = _setup(db, None)

        job_id = submit(store, registry, video)
        run(store, registry, settings)

        assert _result(store, job_id)["voiced"] is False


class TestWithAVoice:
    def test_every_line_is_spoken_and_fitted(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, synthesis)

        job_id = submit(
            store, registry, video, target_language="en", voice_profile_id=profile
        )
        run(store, registry, settings)

        rows = _segments(_result(store, job_id))
        assert synthesis.spoken == [
            "EN: The first sentence ends here.",
            "EN: The second one starts now.",
        ]
        assert all(Path(str(row["speech_path"])).is_file() for row in rows)
        assert all(Path(str(row["fitted_path"])).is_file() for row in rows)
        assert len(media.retimed) == 2

    def test_a_line_too_long_for_its_shot_is_capped_and_reported(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, synthesis)

        job_id = submit(
            store, registry, video, target_language="en", voice_profile_id=profile
        )
        run(store, registry, settings)

        first = _segments(_result(store, job_id))[0]
        # About two seconds of speech for a 1.5-second shot, with the next
        # line starting immediately: compression is capped and the rest is
        # an overflow for a human to fix.
        assert media.retimed[0][2] == pytest.approx(1.15)
        assert float(str(first["overflow_s"])) > 0
        logged = [str(e.payload) for e in store.events_after(job_id, 0)]
        assert any("run past their shot" in line for line in logged)

    def test_a_second_dub_of_the_same_lines_renders_nothing(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
    ) -> None:
        store, registry, _media = _setup(db, synthesis)

        for _ in range(2):
            submit(
                store, registry, video, target_language="en", voice_profile_id=profile
            )
            run(store, registry, settings)

        assert len(synthesis.spoken) == 2, "the pieces are named by their content"

    def test_a_human_edit_is_what_gets_spoken_and_the_fit_is_stored(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
    ) -> None:
        with session_scope(db) as session:
            project = Dub(
                source_path=str(video),
                source_label=video.name,
                target_language="en",
                voice_profile_id=profile,
            )
            session.add(project)
            session.flush()
            dub_id = project.id
            session.add(
                DubSegment(
                    dub_id=dub_id,
                    index=0,
                    start_seconds=0.0,
                    end_seconds=1.5,
                    source_text="The first sentence ends here.",
                    adapted_text="Short.",
                    content_address="x" * 64,
                    edited=True,
                )
            )
        store, registry, _media = _setup(db, synthesis)

        job_id = submit(
            store,
            registry,
            video,
            target_language="en",
            voice_profile_id=profile,
            dub_id=dub_id,
        )
        run(store, registry, settings)

        _result(store, job_id)
        assert synthesis.spoken[0] == "Short."
        with session_scope(db) as session:
            fitted = [
                row.fitted_seconds
                for row in session.query(DubSegment).order_by(DubSegment.index)
            ]
        assert all(value is not None and value > 0 for value in fitted)


class TestRefusedAtIngest:
    def test_a_voice_in_the_wrong_language_names_one_that_fits(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
    ) -> None:
        store, registry, media = _setup(db, synthesis)

        job_id = submit(store, registry, video, voice_profile_id=profile)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "stage 0 (ingest)" in (job.error or "")
        assert "speaks en-US, but this dub is into de" in (job.error or "")
        assert "voxforge models install piper de_DE-thorsten-medium" in (
            job.error or ""
        )
        assert media.demuxed == []

    @pytest.mark.parametrize(
        ("with_engine", "profile_id", "expected"),
        [
            (False, None, "no speech engine is available"),
            (True, "missing", "no voice profile with id missing"),
        ],
    )
    def test_before_any_work(
        self,
        db: DbEngine,
        settings: Settings,
        video: Path,
        synthesis: Counting,
        profile: str,
        with_engine: bool,
        profile_id: str | None,
        expected: str,
    ) -> None:
        store, registry, media = _setup(db, synthesis if with_engine else None)

        job_id = submit(
            store,
            registry,
            video,
            target_language="en",
            voice_profile_id=profile_id or profile,
        )
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert expected in (job.error or "")
        assert media.demuxed == []
