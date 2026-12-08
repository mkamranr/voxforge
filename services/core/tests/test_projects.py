"""``.voxproj`` round trips, determinism and refusals (ADR-030)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine as DbEngine

from voxforge_core import Settings
from voxforge_core.archives import Limits
from voxforge_core.consent import ConsentClass
from voxforge_core.db import Base, VoiceProfile, create_database_engine, session_scope
from voxforge_core.db.books import BookProject
from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.longform.store import book_dir
from voxforge_core.projects import (
    ProjectRefused,
    export_project,
    import_project,
)
from voxforge_core.projects.format import canonical_json

LIMITS = Limits(members=1000, member_bytes=64 * 1024**2, total_bytes=256 * 1024**2)
SPEECH = "a" * 64
FIT = "b" * 64
FIXTURES = Path(__file__).parent / "fixtures" / "voxproj"


def _fresh(tmp_path: Path, name: str) -> tuple[DbEngine, Path]:
    data = tmp_path / name
    settings = Settings(_env_file=None, data_dir=data)
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    return engine, data


@pytest.fixture
def dub_id(db: DbEngine, settings: Settings, profile: str, tmp_path: Path) -> str:
    video = tmp_path / "talk.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x01" * 512)
    with session_scope(db) as session:
        dub = Dub(
            source_path=str(video),
            source_label="talk.mp4",
            source_language="en",
            target_language="es",
            duration_seconds=12.0,
            voice_profile_id=profile,
        )
        session.add(dub)
        session.flush()
        root = project_dir(settings.data_dir, dub.id)
        for folder, address in (("speech", SPEECH), ("fit", FIT)):
            piece = root / folder / f"{address[:32]}.wav"
            piece.parent.mkdir(parents=True, exist_ok=True)
            piece.write_bytes(b"RIFF" + folder.encode() * 100)
        for index in range(2):
            session.add(
                DubSegment(
                    dub_id=dub.id,
                    index=index,
                    start_seconds=index * 5.0,
                    end_seconds=index * 5.0 + 4.0,
                    source_text=f"Line {index}.",
                    adapted_text=f"Línea {index}.",
                    speaker="speaker-1",
                    content_address="c" * 64,
                    speech_address=SPEECH,
                    fit_address=FIT,
                    fitted_path=str(root / "fit" / f"{FIT[:32]}.wav"),
                    direction="a bit slower",
                )
            )
        session.add(
            DubSpeaker(dub_id=dub.id, speaker="speaker-1", voice_profile_id=profile)
        )
        return dub.id


@pytest.fixture
def book_id(db: DbEngine, settings: Settings, profile: str) -> str:
    with session_scope(db) as session:
        book = BookProject(
            title="Two Rooms",
            author="A. Writer",
            source_kind="script",
            source_label="two.txt",
            script="# Two Rooms\n\n## One\n\nIt was quiet.\n",
            cast_json=json.dumps({"narrator": profile}),
        )
        session.add(book)
        session.flush()
        root = book_dir(settings.data_dir, book.id)
        cover = root / "cover.png"
        cover.parent.mkdir(parents=True, exist_ok=True)
        cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        book.cover_path = str(cover)
        piece = root / "speech" / f"{SPEECH[:32]}.wav"
        piece.parent.mkdir(parents=True, exist_ok=True)
        piece.write_bytes(b"RIFF" * 50)
        return book.id


class TestDub:
    def test_round_trip_into_a_fresh_data_directory(
        self, db: DbEngine, settings: Settings, dub_id: str, tmp_path: Path
    ) -> None:
        file = tmp_path / "talk.voxproj"
        result = export_project(db, settings.data_dir, "dub", dub_id, file)
        assert result.audio_files == 2 and result.voices == 1

        other_db, other_data = _fresh(tmp_path, "elsewhere")
        opened = import_project(other_db, other_data, file, LIMITS)
        assert (opened.kind, opened.voices_created, opened.audio_files) == ("dub", 1, 2)

        with session_scope(other_db) as session:
            dub = session.get(Dub, opened.project_id)
            assert dub is not None
            lines = sorted(dub.segments, key=lambda s: s.index)
            assert [s.adapted_text for s in lines] == ["Línea 0.", "Línea 1."]
            assert {s.speech_address for s in lines} == {SPEECH}
            root = project_dir(other_data, dub.id)
            assert lines[0].fitted_path == str(root / "fit" / f"{FIT[:32]}.wav")
            assert (
                Path(dub.source_path).read_bytes().startswith(b"\x00\x00\x00\x18ftyp")
            )
            assert dub.export_stale
            voice = session.get(VoiceProfile, dub.voice_profile_id)
            assert voice is not None
            assert voice.consent_class is ConsentClass.LICENSED
            assert voice.consent_reference == "Blizzard Challenge 2011 corpus"
            assert voice.imported_from and "talk.voxproj" in voice.imported_from
            assert dub.speakers[0].voice_profile_id == voice.id
        assert (root / "speech" / f"{SPEECH[:32]}.wav").is_file()

    def test_a_matching_voice_is_reused(
        self, db: DbEngine, settings: Settings, dub_id: str, tmp_path: Path
    ) -> None:
        file = tmp_path / "talk.voxproj"
        export_project(db, settings.data_dir, "dub", dub_id, file)
        opened = import_project(db, settings.data_dir, file, LIMITS)
        assert (opened.voices_created, opened.voices_reused) == (0, 1)
        with session_scope(db) as session:
            assert len(list(session.scalars(select(VoiceProfile)))) == 1

    def test_two_exports_are_byte_identical(
        self, db: DbEngine, settings: Settings, dub_id: str, tmp_path: Path
    ) -> None:
        first, second = tmp_path / "1.voxproj", tmp_path / "2.voxproj"
        export_project(db, settings.data_dir, "dub", dub_id, first)
        export_project(db, settings.data_dir, "dub", dub_id, second)
        assert first.read_bytes() == second.read_bytes()

    def test_lean_leaves_the_audio_out(
        self, db: DbEngine, settings: Settings, dub_id: str, tmp_path: Path
    ) -> None:
        file = tmp_path / "lean.voxproj"
        result = export_project(db, settings.data_dir, "dub", dub_id, file, lean=True)
        assert result.audio_files == 0
        with zipfile.ZipFile(file) as archive:
            names = archive.namelist()
        assert not any(name.startswith("audio/") for name in names)
        assert any(name.startswith("media/") for name in names)

    def test_the_json_diffs(
        self, db: DbEngine, settings: Settings, dub_id: str, tmp_path: Path
    ) -> None:
        file = tmp_path / "talk.voxproj"
        export_project(db, settings.data_dir, "dub", dub_id, file)
        with zipfile.ZipFile(file) as archive:
            raw = archive.read("project.json")
            assert archive.namelist()[-1] == "manifest.json"
        assert raw == canonical_json(json.loads(raw))
        assert str(settings.data_dir) not in raw.decode()


class TestBook:
    def test_round_trip(
        self, db: DbEngine, settings: Settings, book_id: str, tmp_path: Path
    ) -> None:
        file = tmp_path / "book.voxproj"
        export_project(db, settings.data_dir, "book", book_id, file)
        with zipfile.ZipFile(file) as archive:
            assert archive.read("script.txt").decode() == (
                "# Two Rooms\n\n## One\n\nIt was quiet.\n"
            )
        other_db, other_data = _fresh(tmp_path, "elsewhere")
        opened = import_project(other_db, other_data, file, LIMITS)
        with session_scope(other_db) as session:
            book = session.get(BookProject, opened.project_id)
            assert book is not None and book.title == "Two Rooms"
            cast = json.loads(book.cast_json)
            assert session.get(VoiceProfile, cast["narrator"]) is not None
            assert book.cover_path and Path(book.cover_path).is_file()
        root = book_dir(other_data, opened.project_id)
        assert (root / "speech" / f"{SPEECH[:32]}.wav").is_file()

    def test_unknown_projects_are_lookup_errors(
        self, db: DbEngine, settings: Settings, tmp_path: Path
    ) -> None:
        with pytest.raises(LookupError):
            export_project(
                db, settings.data_dir, "book", "nope", tmp_path / "x.voxproj"
            )


def _rewrite(source: Path, target: Path, change: dict[str, bytes | None]) -> None:
    """Copy an archive, replacing or dropping entries; None drops."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            if info.filename in change:
                continue
            new.writestr(info, old.read(info))
        for name, content in change.items():
            if content is not None:
                new.writestr(name, content)


class TestRefusals:
    @pytest.fixture
    def exported(
        self, db: DbEngine, settings: Settings, book_id: str, tmp_path: Path
    ) -> Path:
        file = tmp_path / "book.voxproj"
        export_project(db, settings.data_dir, "book", book_id, file)
        return file

    def _manifest(self, file: Path) -> dict[str, object]:
        with zipfile.ZipFile(file) as archive:
            loaded: dict[str, object] = json.loads(archive.read("manifest.json"))
            return loaded

    def _refused(self, db: DbEngine, data: Path, file: Path) -> str:
        with pytest.raises(ProjectRefused) as caught:
            import_project(db, data, file, LIMITS)
        return str(caught.value)

    def test_a_newer_format_says_what_it_needs(
        self, db: DbEngine, settings: Settings, exported: Path, tmp_path: Path
    ) -> None:
        manifest = self._manifest(exported) | {"format_version": 99}
        bad = tmp_path / "newer.voxproj"
        _rewrite(exported, bad, {"manifest.json": canonical_json(manifest)})
        assert "format 99" in self._refused(db, settings.data_dir, bad)

    def test_a_damaged_entry(
        self, db: DbEngine, settings: Settings, exported: Path, tmp_path: Path
    ) -> None:
        bad = tmp_path / "damaged.voxproj"
        _rewrite(exported, bad, {"script.txt": b"# Something else\n"})
        assert "checksum" in self._refused(db, settings.data_dir, bad)

    def test_an_unlisted_entry(
        self, db: DbEngine, settings: Settings, exported: Path, tmp_path: Path
    ) -> None:
        bad = tmp_path / "extra.voxproj"
        _rewrite(exported, bad, {"run-me.sh": b"echo hi"})
        assert "not in its manifest" in self._refused(db, settings.data_dir, bad)

    def test_not_a_project(
        self, db: DbEngine, settings: Settings, tmp_path: Path
    ) -> None:
        bad = tmp_path / "plain.voxproj"
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("hello.txt", "hi")
        assert "manifest" in self._refused(db, settings.data_dir, bad)

    def test_a_voice_whose_consent_needs_a_reference(
        self, db: DbEngine, settings: Settings, exported: Path, tmp_path: Path
    ) -> None:
        manifest = self._manifest(exported)
        voices = manifest["voices"]
        assert isinstance(voices, list)
        voices[0]["consent"]["reference"] = None
        bad = tmp_path / "consent.voxproj"
        _rewrite(exported, bad, {"manifest.json": canonical_json(manifest)})
        other_db, other_data = _fresh(tmp_path, "elsewhere")
        assert "consent reference" in self._refused(other_db, other_data, bad)
        with session_scope(other_db) as session:
            assert list(session.scalars(select(VoiceProfile))) == []


@pytest.mark.parametrize("fixture", sorted(FIXTURES.glob("*.voxproj")), ids=str)
def test_every_frozen_format_still_opens(fixture: Path, tmp_path: Path) -> None:
    """Each format version's first export, kept and opened forever."""
    other_db, other_data = _fresh(tmp_path, "elsewhere")
    opened = import_project(other_db, other_data, fixture, LIMITS)
    assert opened.kind in ("dub", "book")
    with session_scope(other_db) as session:
        voices = list(session.scalars(select(VoiceProfile)))
        assert voices and all(v.imported_from for v in voices)
