"""``voxforge narrate``, ``books`` and ``batch`` (ADR-026)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_cli.__main__ import main
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds import narrate
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.store import get_book

SCRIPT = (
    "---\ntitle: The Hall\nauthor: Ann\n---\n\n# One\n\nIt was dark.\n\n@bo: Hello?\n"
)


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return engine


@pytest.fixture
def voices(db: Engine) -> dict[str, str]:
    ids: dict[str, str] = {}
    with session_scope(db) as session:
        for name in ("Narrator", "Bo"):
            profile = VoiceProfile(
                name=name,
                engine_id="piper",
                engine_voice_id="en_US-lessac-medium",
                consent_class=ConsentClass.SYNTHETIC,
            )
            session.add(profile)
            session.flush()
            ids[name] = profile.id
    return ids


@pytest.fixture
def script(tmp_path: Path) -> Path:
    path = tmp_path / "hall.voxscript"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


def _json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    value = json.loads(capsys.readouterr().out)
    assert isinstance(value, dict)
    return value


class TestNarrate:
    def test_imports_casts_and_queues(
        self,
        db: Engine,
        voices: dict[str, str],
        script: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code = main(
            [
                "--json",
                "narrate",
                str(script),
                "--cast",
                "narrator=Narrator",
                "--cast",
                "Bo=Bo",
            ]
        )
        assert code == ExitCode.OK
        body = _json(capsys)
        job = JobStore(db).get(str(body["job_id"]))
        assert job is not None
        assert tuple(s.name for s in job.stages) == narrate.STAGE_NAMES
        record = get_book(db, str(body["book_id"]))
        assert record is not None
        assert record.cast == {"narrator": voices["Narrator"], "bo": voices["Bo"]}
        assert record.last_job_id == job.id

    def test_an_incomplete_cast_imports_but_does_not_queue(
        self,
        db: Engine,
        voices: dict[str, str],
        script: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        code = main(["narrate", str(script), "--cast", "narrator=Narrator"])
        assert code == ExitCode.POLICY
        assert "no voice for bo" in capsys.readouterr().err
        assert JobStore(db).list_jobs() == []

    @pytest.mark.parametrize(
        ("cast", "expected"),
        [("narrator=Nobody", ExitCode.NOT_FOUND), ("narrator", ExitCode.POLICY)],
    )
    def test_a_bad_cast_imports_nothing(
        self, db: Engine, voices: dict[str, str], script: Path, cast: str, expected: int
    ) -> None:
        assert main(["narrate", str(script), "--cast", cast]) == expected
        assert main(["--json", "books", "list"]) == ExitCode.OK

    def test_a_refused_file(self, db: Engine, tmp_path: Path) -> None:
        path = tmp_path / "x.docx"
        path.write_bytes(b"x")
        assert main(["narrate", str(path)]) == ExitCode.POLICY

    def test_no_watermark_needs_a_reason(self, db: Engine, script: Path) -> None:
        assert main(["narrate", str(script), "--no-watermark"]) == ExitCode.POLICY


class TestBooks:
    @pytest.fixture
    def book_id(
        self, db: Engine, script: Path, capsys: pytest.CaptureFixture[str]
    ) -> str:
        main(["narrate", str(script)])
        capsys.readouterr()
        main(["--json", "books", "list"])
        books = _json(capsys)["books"]
        assert isinstance(books, list)
        return str(books[0]["id"])

    def test_show_and_script(
        self, book_id: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--json", "books", "show", book_id]) == ExitCode.OK
        shown = _json(capsys)
        assert shown["chapters"] == ["One"]
        assert shown["missing_cast"] == ["narrator", "bo"]
        assert main(["--json", "books", "script", book_id]) == ExitCode.OK
        assert str(_json(capsys)["script"]).startswith("---\ntitle: The Hall")

    def test_edit(
        self, book_id: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        good = tmp_path / "new.voxscript"
        good.write_text("# Two\n\nText.\n", encoding="utf-8")
        assert main(["--json", "books", "edit", book_id, str(good)]) == ExitCode.OK
        assert _json(capsys)["chapters"] == ["Two"]

        bad = tmp_path / "bad.voxscript"
        bad.write_text("fine\n\n@ broken", encoding="utf-8")
        assert main(["books", "edit", book_id, str(bad)]) == ExitCode.POLICY
        assert "line 3" in capsys.readouterr().err
        missing = str(tmp_path / "none")
        assert main(["books", "edit", book_id, missing]) == ExitCode.NOT_FOUND

    def test_cast_then_render(
        self,
        db: Engine,
        book_id: str,
        voices: dict[str, str],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        assert main(["books", "render", book_id]) == ExitCode.POLICY
        assert main(["books", "cast", book_id, "narrator=Narrator"]) == ExitCode.OK
        assert main(["books", "cast", book_id, "bo=Bo"]) == ExitCode.OK
        record = get_book(db, book_id)
        assert record is not None
        assert record.cast == {"narrator": voices["Narrator"], "bo": voices["Bo"]}
        capsys.readouterr()
        assert main(["--json", "books", "render", book_id]) == ExitCode.OK
        job_id = _json(capsys)["job_id"]
        rendered = get_book(db, book_id)
        assert rendered is not None
        assert rendered.last_job_id == job_id

    def test_unknown_book(self, db: Engine) -> None:
        assert main(["books", "show", "nope"]) == ExitCode.NOT_FOUND
        assert main(["books", "render", "nope"]) == ExitCode.NOT_FOUND


class TestBatch:
    def test_good_and_missing_files(
        self,
        db: Engine,
        voices: dict[str, str],
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        good = tmp_path / "a.txt"
        good.write_text("# A\n\nOne.\n", encoding="utf-8")
        code = main(
            [
                "--json",
                "batch",
                str(good),
                str(tmp_path / "missing.epub"),
                "--cast",
                "narrator=Narrator",
                "--label",
                "Shelf",
            ]
        )
        assert code == ExitCode.OK
        body = _json(capsys)
        items = body["items"]
        assert isinstance(items, list)
        assert [i["state"] for i in items] == ["queued", "refused"]
        assert "is not a file" in items[1]["error"]

    def test_unknown_voice_refuses_the_batch(self, db: Engine, tmp_path: Path) -> None:
        good = tmp_path / "a.txt"
        good.write_text("Text.", encoding="utf-8")
        code = main(["batch", str(good), "--cast", "narrator=Nobody"])
        assert code == ExitCode.NOT_FOUND
