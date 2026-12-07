"""The ``narrate`` job: plan, render, assemble, export (ADR-026).

Synthesis is the real service over the fake TTS engine. ffmpeg is a stub that
records the chapter list and metadata it was given and writes a placeholder.
"""

from __future__ import annotations

import json
import wave
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from dub_support import Counting, run
from longform_support import PNG
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import narrate
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.importers import Imported
from voxforge_core.longform.script import parse
from voxforge_core.longform.store import create_book, get_book, save_script, set_cast
from voxforge_core.media.probe import MediaProbe, VideoStream
from voxforge_core.synthesis import SynthesisService

SCRIPT = """---
title: Two Rooms
author: A. Writer
---

# The Hall

It was dark.

@ann: Is anyone there?

@ann(slower): Hello?

# The Stair

Nobody answered.
"""


@dataclass
class StubMedia:
    encoded: list[dict[str, object]] = field(default_factory=list)
    retimed: list[Path] = field(default_factory=list)
    #: Whether the written file is found to carry its cover.
    cover_kept: bool = True

    def probe(self, source: Path) -> MediaProbe:
        video = (VideoStream(1, "png", 8, 8, None),) if self.cover_kept else ()
        return MediaProbe(duration_s=1.0, audio=(), video=video)

    def retime(
        self, source: Path, destination: Path, *, speed: float, sample_rate_hz: int
    ) -> None:  # pragma: no cover - the fake engine speaks at the book's rate
        self.retimed.append(source)

    def encode_audiobook(
        self,
        chapter_list: Path,
        metadata: Path,
        destination: Path,
        *,
        cover: Path | None = None,
        should_stop: object = None,
    ) -> None:
        self.encoded.append(
            {
                "list": chapter_list.read_text("utf-8"),
                "metadata": metadata.read_text("utf-8"),
                "cover": cover,
            }
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"m4b")


@pytest.fixture
def counting(service: SynthesisService) -> Counting:
    return Counting(service)


@pytest.fixture
def second_voice(db: DbEngine, profile: str) -> str:
    with session_scope(db) as session:
        original = session.get(VoiceProfile, profile)
        assert original is not None
        record = VoiceProfile(
            name="Ann",
            engine_id=original.engine_id,
            engine_voice_id=original.engine_voice_id,
            consent_class=original.consent_class,
            consent_reference="Ann's signed release, 2026-12-01",
            settings_json=json.dumps({"noise_scale": 0.5}),
        )
        session.add(record)
        session.flush()
        return record.id


@dataclass
class Rig:
    store: JobStore
    registry: JobRegistry
    media: StubMedia
    settings: Settings
    db: DbEngine

    def render(self, book_id: str) -> dict[str, object]:
        job_id = narrate.enqueue_narrate(self.store, book_id)
        run(self.store, self.registry, self.settings)
        job = self.store.get(job_id)
        assert job is not None
        assert job.state is JobState.SUCCEEDED, job.error
        assert job.result is not None
        return dict(job.result)


@pytest.fixture
def rig(db: DbEngine, settings: Settings, counting: Counting) -> Rig:
    media = StubMedia()
    registry = JobRegistry()
    registry.register(
        narrate.definition(
            narrate.NarrateServices(
                db=db,
                media=media,  # type: ignore[arg-type]
                synthesis=counting,  # type: ignore[arg-type]
            )
        )
    )
    return Rig(JobStore(db), registry, media, settings, db)


@pytest.fixture
def book_id(rig: Rig, profile: str, second_voice: str) -> str:
    created = create_book(
        rig.db, rig.settings.data_dir, Imported(parse(SCRIPT), "script"), "two.txt"
    )
    set_cast(rig.db, created, {"narrator": profile, "ann": second_voice})
    return created


class TestFirstRender:
    def test_speaks_assembles_and_exports(
        self, rig: Rig, book_id: str, counting: Counting
    ) -> None:
        result = rig.render(book_id)
        assert counting.spoken == [
            "The Hall",
            "It was dark.",
            "Is anyone there?",
            "Hello?",
            "The Stair",
            "Nobody answered.",
        ]
        assert result["chapters"] == 2
        assert (result["spoken"], result["written"], result["reused"]) == (6, 2, False)

        export = Path(str(result["export_path"]))
        assert export.name.startswith("two-rooms-") and export.suffix == ".m4b"
        record = get_book(rig.db, book_id)
        assert record is not None and record.export_path == str(export)

        encoded = rig.media.encoded[0]
        metadata = str(encoded["metadata"])
        assert "title=Two Rooms" in metadata and "artist=A. Writer" in metadata
        assert metadata.count("[CHAPTER]") == 2
        assert "title=The Hall" in metadata and "title=The Stair" in metadata
        assert str(encoded["list"]).count("file '") == 2

    def test_each_chapter_is_a_watermark_period_long(
        self, rig: Rig, book_id: str
    ) -> None:
        rig.render(book_id)
        chapters = list(
            (rig.settings.data_dir / "books" / book_id / "chapters").glob("*.wav")
        )
        assert len(chapters) == 2
        for path in chapters:
            with wave.open(str(path), "rb") as handle:
                assert handle.getnframes() % (512 * 16) == 0

    def test_notes_and_profile_settings_reach_the_engine(
        self, rig: Rig, book_id: str, counting: Counting
    ) -> None:
        rig.render(book_id)
        by_text = dict(zip(counting.spoken, counting.settings, strict=True))
        assert by_text["Is anyone there?"] == {"noise_scale": 0.5}
        assert by_text["Hello?"]["noise_scale"] == 0.5
        assert float(by_text["Hello?"]["length_scale"]) > 1.0  # type: ignore[arg-type]
        assert by_text["It was dark."] == {}

    def test_the_provenance_names_every_voice(
        self, rig: Rig, book_id: str, second_voice: str
    ) -> None:
        result = rig.render(book_id)
        manifest = json.loads(Path(str(result["manifest_path"])).read_text("utf-8"))
        assert set(manifest["cast"]) == {"narrator", "ann"}
        assert manifest["cast"]["ann"]["profile_id"] == second_voice
        assert manifest["cast"]["ann"]["consent_reference"].startswith("Ann's")
        assert manifest["watermark"]["present"] is True
        assert manifest["book"]["chapters"] == ["The Hall", "The Stair"]
        starts = manifest["book"]["chapter_starts"]
        assert starts[0] == 0.0
        assert 0 < starts[1] < result["duration_seconds"]


class TestCover:
    def _book(self, rig: Rig, profile: str, second_voice: str) -> str:
        imported = Imported(parse(SCRIPT), "epub", PNG, ".png")
        created = create_book(rig.db, rig.settings.data_dir, imported, "c.epub")
        set_cast(rig.db, created, {"narrator": profile, "ann": second_voice})
        return created

    def test_the_cover_is_attached(
        self, rig: Rig, profile: str, second_voice: str
    ) -> None:
        rig.render(self._book(rig, profile, second_voice))
        cover = rig.media.encoded[0]["cover"]
        assert isinstance(cover, Path) and cover.read_bytes() == PNG

    def test_a_dropped_cover_is_reported(
        self, rig: Rig, profile: str, second_voice: str
    ) -> None:
        rig.media.cover_kept = False
        book_id = self._book(rig, profile, second_voice)
        job_id = narrate.enqueue_narrate(rig.store, book_id)
        run(rig.store, rig.registry, rig.settings)
        events = rig.store.events_after(job_id, 0, 500)
        assert any("could not be read and was left out" in str(e) for e in events)


class TestRenderingAgain:
    def test_an_unchanged_book_speaks_nothing_and_reuses_the_export(
        self, rig: Rig, book_id: str, counting: Counting
    ) -> None:
        rig.render(book_id)
        counting.spoken.clear()
        result = rig.render(book_id)
        assert counting.spoken == []
        assert (result["spoken"], result["written"], result["reused"]) == (0, 0, True)
        assert len(rig.media.encoded) == 1

    def test_one_edit_speaks_one_paragraph_and_writes_one_chapter(
        self, rig: Rig, book_id: str, counting: Counting
    ) -> None:
        first = rig.render(book_id)
        counting.spoken.clear()
        save_script(rig.db, book_id, SCRIPT.replace("Nobody answered.", "Silence."))
        result = rig.render(book_id)
        assert counting.spoken == ["Silence."]
        assert (result["spoken"], result["written"], result["reused"]) == (1, 1, False)
        assert result["export_path"] != first["export_path"]
        exports = list(Path(str(result["export_path"])).parent.glob("*.m4b"))
        assert exports == [Path(str(result["export_path"]))]

    def test_a_second_request_while_one_waits_joins_it(
        self, rig: Rig, book_id: str
    ) -> None:
        first = narrate.enqueue_narrate(rig.store, book_id)
        assert narrate.enqueue_narrate(rig.store, book_id) == first


class TestRefusals:
    def test_a_speaker_without_a_voice_fails_before_speaking(
        self, rig: Rig, book_id: str, profile: str, counting: Counting
    ) -> None:
        set_cast(rig.db, book_id, {"narrator": profile})
        job_id = narrate.enqueue_narrate(rig.store, book_id)
        run(rig.store, rig.registry, rig.settings)
        job = rig.store.get(job_id)
        assert job is not None and job.state is JobState.FAILED
        assert "no voice for ann" in (job.error or "")
        assert counting.spoken == []

    def test_a_missing_book_fails(self, rig: Rig) -> None:
        job_id = narrate.enqueue_narrate(rig.store, "nope")
        run(rig.store, rig.registry, rig.settings)
        job = rig.store.get(job_id)
        assert job is not None and job.state is JobState.FAILED
        assert "no book" in (job.error or "")

    def test_no_speech_engine(
        self, db: DbEngine, settings: Settings, book_id: str
    ) -> None:
        registry = JobRegistry()
        registry.register(
            narrate.definition(
                narrate.NarrateServices(db=db, media=StubMedia(), synthesis=None)  # type: ignore[arg-type]
            )
        )
        store = JobStore(db)
        job_id = narrate.enqueue_narrate(store, book_id)
        run(store, registry, settings)
        job = store.get(job_id)
        assert job is not None and "no speech engine" in (job.error or "")


class TestResume:
    def test_a_crash_mid_render_keeps_what_was_spoken(
        self,
        rig: Rig,
        book_id: str,
        counting: Counting,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}
        original = counting.render_one

        def dying(plan: object, text: str) -> object:
            calls["n"] += 1
            if calls["n"] == 4:
                raise RuntimeError("engine died")
            return original(plan, text)  # type: ignore[arg-type]

        monkeypatch.setattr(counting, "render_one", dying)
        job_id = narrate.enqueue_narrate(rig.store, book_id)
        run(rig.store, rig.registry, rig.settings)
        failed = rig.store.get(job_id)
        assert failed is not None and failed.state is JobState.FAILED

        monkeypatch.setattr(counting, "render_one", original)
        counting.spoken.clear()
        result = rig.render(book_id)
        assert counting.spoken == ["Hello?", "The Stair", "Nobody answered."]
        assert result["spoken"] == 3
