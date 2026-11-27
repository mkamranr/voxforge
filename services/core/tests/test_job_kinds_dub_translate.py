"""The dub job's translate stage.

Three situations, and they are deliberately not the same failure. No engine
installed is a setup problem and says so. An engine that breaks is a real
failure. A *reviewer* that breaks is neither -- the literal translation stands
and the dub continues, because losing forty minutes of pipeline to one HTTP
error on an optional quality pass would be the wrong trade (ADR-019).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore


class StubTranslator:
    """The local MT engine."""

    def __init__(self, prefix: str = "DE:") -> None:
        """Prefix rather than translate, and remember what was asked."""
        self.prefix = prefix
        self.calls: list[tuple[str, str | None, str]] = []

    def translate(self, text: str, source: str | None, target: str) -> str:
        self.calls.append((text, source, target))
        return f"{self.prefix} {text}"


class BrokenTranslator:
    def translate(self, text: str, source: str | None, target: str) -> str:
        raise RuntimeError("model not installed")


class StubReviewer:
    """The optional endpoint."""

    def __init__(self, *, fail: bool = False) -> None:
        """Return canned passes, or raise on every one if ``fail``."""
        self.fail = fail

    def critique(self, source: str, literal: str, target: str) -> str:
        if self.fail:
            raise RuntimeError("endpoint unreachable")
        return "Too literal."

    def adapt(
        self,
        source: str,
        literal: str,
        critique: str,
        target: str,
        max_chars: int | None,
        tone: str | None = None,
    ) -> str:
        if self.fail:
            raise RuntimeError("endpoint unreachable")
        return f"ADAPTED: {source}"


@pytest.fixture
def video(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


@pytest.fixture
def dub_id(db: DbEngine) -> str:
    with session_scope(db) as session:
        row = Dub(
            source_path="/videos/clip.mp4",
            source_label="clip.mp4",
            target_language="de",
        )
        session.add(row)
        session.flush()
        return row.id


def _registry(db: DbEngine, translator: object, reviewer: object = None) -> JobRegistry:
    built = JobRegistry()
    built.register(
        dub.definition(
            dub.DubServices(
                media=StubMedia(),  # type: ignore[arg-type]
                transcription=StubTranscription(),  # type: ignore[arg-type]
                db=db,
                translator=translator,  # type: ignore[arg-type]
                reviewer=reviewer,  # type: ignore[arg-type]
            )
        )
    )
    return built


class TestTheOfflinePath:
    def test_translates_every_segment(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        translator = StubTranslator()
        store, registry = JobStore(db), _registry(db, translator)
        submit(store, registry, video)
        run(store, registry, settings)

        assert [call[0] for call in translator.calls] == [
            "The first sentence ends here.",
            "The second one starts now.",
        ]

    def test_passes_the_target_language_through(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        translator = StubTranslator()
        store, registry = JobStore(db), _registry(db, translator)
        submit(store, registry, video)
        run(store, registry, settings)

        assert translator.calls[0][2] == "de"

    def test_the_literal_translation_is_what_gets_used(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry = JobStore(db), _registry(db, StubTranslator())
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        first = job.result["segments"][0]  # type: ignore[index]
        assert first["literal_text"].startswith("DE:")
        assert first["adapted_text"] is None
        assert first["critique"] is None


class TestTheChain:
    def test_runs_when_a_reviewer_is_configured(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry = JobStore(db), _registry(db, StubTranslator(), StubReviewer())
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        first = job.result["segments"][0]  # type: ignore[index]
        assert first["critique"] == "Too literal."
        assert first["adapted_text"].startswith("ADAPTED:")

    def test_a_broken_endpoint_does_not_fail_the_dub(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        """The literal translation stands and the pipeline continues."""
        store, registry = (
            JobStore(db),
            _registry(db, StubTranslator(), StubReviewer(fail=True)),
        )
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        first = job.result["segments"][0]  # type: ignore[index]
        assert first["literal_text"].startswith("DE:")
        assert first["adapted_text"] is None


class TestWithoutAnEngine:
    def test_no_translator_is_a_setup_problem_with_a_clear_message(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        """Not a traceback. The user can install their way out of this."""
        store, registry = JobStore(db), _registry(db, None)
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED
        assert "translation engine" in (job.error or "")

    def test_the_segments_survive_a_missing_engine(
        self, db: DbEngine, settings: Settings, video: Path, dub_id: str
    ) -> None:
        """Keep the segments when the engine is missing.

        Stage 5 already persisted them, so the transcript is not lost and
        source-language subtitles still export.
        """
        store, registry = JobStore(db), _registry(db, None)
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            assert session.query(DubSegment).count() == 2

    def test_a_broken_engine_fails_the_job(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store, registry = JobStore(db), _registry(db, BrokenTranslator())
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.FAILED


class TestPersistence:
    def test_translations_reach_the_segment_rows(
        self, db: DbEngine, settings: Settings, video: Path, dub_id: str
    ) -> None:
        store, registry = JobStore(db), _registry(db, StubTranslator(), StubReviewer())
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            row = session.query(DubSegment).order_by(DubSegment.index).first()
            assert row is not None
            assert row.literal_text is not None
            assert row.critique == "Too literal."
            assert row.adapted_text is not None

    def test_a_human_edit_is_not_overwritten_by_a_re_run(
        self, db: DbEngine, settings: Settings, video: Path, dub_id: str
    ) -> None:
        """Preserve a human edit across a re-run.

        `edited` exists for exactly this: regenerating over someone's wording
        is the failure the flag was added to prevent.
        """
        store, registry = JobStore(db), _registry(db, StubTranslator())
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            row = session.query(DubSegment).order_by(DubSegment.index).first()
            assert row is not None
            row.adapted_text = "Meine eigene Fassung."
            row.edited = True

        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            row = session.query(DubSegment).order_by(DubSegment.index).first()
            assert row is not None
            assert row.adapted_text == "Meine eigene Fassung."
            assert row.edited is True


class TestTheReviewerSource:
    """The worker passes a source, not a reviewer, so settings apply per dub."""

    def _registry(self, db: DbEngine, source: object) -> JobRegistry:
        built = JobRegistry()
        built.register(
            dub.definition(
                dub.DubServices(
                    media=StubMedia(),  # type: ignore[arg-type]
                    transcription=StubTranscription(),  # type: ignore[arg-type]
                    db=db,
                    translator=StubTranslator(),
                    reviewer_source=source,  # type: ignore[arg-type]
                )
            )
        )
        return built

    def test_a_reviewer_from_the_source_runs_the_chain(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        store = JobStore(db)
        registry = self._registry(db, StubReviewer)
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.result["segments"][0]["critique"] == "Too literal."  # type: ignore[index]

    def test_the_source_is_asked_again_for_each_dub(
        self, db: DbEngine, settings: Settings, video: Path
    ) -> None:
        answers: list[object] = [None, StubReviewer()]

        def source() -> object:
            return answers[0]

        store = JobStore(db)
        registry = self._registry(db, source)
        first = submit(store, registry, video)
        run(store, registry, settings)
        answers.pop(0)
        second = submit(store, registry, video, target_language="fr")
        run(store, registry, settings)

        first_job, second_job = store.get(first), store.get(second)
        assert first_job is not None and second_job is not None
        assert first_job.result["segments"][0]["critique"] is None  # type: ignore[index]
        assert second_job.result["segments"][0]["critique"] == "Too literal."  # type: ignore[index]
