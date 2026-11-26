"""The segment stage writes its segments into the dubbing schema.

Rows rather than only a job result, because the review UI edits them and M7
looks them up by content address. The job result keeps a copy for the timeline;
the table is what anything else reads.

The interesting property is idempotence. A resumed job re-enters this stage,
and a stage that appended would double every segment on the second run.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dub_support import StubMedia, StubTranscription, StubTranslator, run, submit
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.models import Dub, DubSegment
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


@pytest.fixture
def dub_id(db: DbEngine) -> str:
    with session_scope(db) as session:
        row = Dub(
            source_path="/videos/clip.mp4",
            source_label="clip.mp4",
            target_language="de",
            duration_seconds=600.0,
        )
        session.add(row)
        session.flush()
        return row.id


class TestPersistence:
    def test_writes_a_row_per_segment(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
        dub_id: str,
    ) -> None:
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            rows = session.query(DubSegment).order_by(DubSegment.index).all()
            assert [row.source_text for row in rows] == [
                "The first sentence ends here.",
                "The second one starts now.",
            ]

    def test_rows_carry_their_timings(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
        dub_id: str,
    ) -> None:
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            first = session.query(DubSegment).order_by(DubSegment.index).first()
            assert first is not None
            assert first.end_seconds > first.start_seconds

    def test_rows_carry_a_content_address(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
        dub_id: str,
    ) -> None:
        """M7 regenerates one segment by finding it on this."""
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            addresses = {row.content_address for row in session.query(DubSegment)}
            assert len(addresses) == 2
            assert all(addresses)

    def test_the_detected_language_is_written_back_to_the_dub(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
        dub_id: str,
    ) -> None:
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            assert session.query(Dub).one().source_language == "en"


class TestIdempotence:
    def test_running_twice_does_not_double_the_segments(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
        dub_id: str,
    ) -> None:
        """A resumed job re-enters this stage. Appending would duplicate."""
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)
        submit(store, registry, video, dub_id=dub_id)
        run(store, registry, settings)

        with session_scope(db) as session:
            assert session.query(DubSegment).count() == 2


class TestWithoutADub:
    def test_the_stage_still_works_with_no_dub_id(
        self,
        store: JobStore,
        registry: JobRegistry,
        settings: Settings,
        db: DbEngine,
        video: Path,
    ) -> None:
        """The CLI submits dubs with no project row behind them.

        Persisting is what a project wants; the pipeline itself does not need
        one to run.
        """
        job_id = submit(store, registry, video)
        run(store, registry, settings)

        job = store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        with session_scope(db) as session:
            assert session.query(DubSegment).count() == 0
