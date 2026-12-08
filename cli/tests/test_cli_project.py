"""``voxforge project export|import`` (ADR-030)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxforge_cli.__main__ import main
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings
from voxforge_core.db import Base, VoiceProfile, create_database_engine, session_scope
from voxforge_core.longform.importers import Imported
from voxforge_core.longform.script import parse
from voxforge_core.longform.store import create_book, set_cast

SCRIPT = "# Two Rooms\n\n## One\n\nIt was quiet.\n"


def _data(tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / name))
    settings = Settings(_env_file=None, data_dir=tmp_path / name)
    settings.ensure_data_dirs()
    return settings


def _book(settings: Settings) -> str:
    db = create_database_engine(settings.database_path)
    Base.metadata.create_all(db)
    with session_scope(db) as session:
        session.add(
            VoiceProfile(
                name="Narrator",
                engine_id="piper",
                engine_voice_id="en_US-lessac-medium",
                consent_class="synthetic",
            )
        )
    book_id = create_book(
        db, settings.data_dir, Imported(parse(SCRIPT), "script"), "two.txt"
    )
    set_cast(db, book_id, {"narrator": _voice_id(db)})
    db.dispose()
    return book_id


def _voice_id(db: object) -> str:
    from sqlalchemy import select

    with session_scope(db) as session:  # type: ignore[arg-type]
        return str(session.scalars(select(VoiceProfile.id)).one())


def test_export_then_import_elsewhere(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    here = _data(tmp_path, "here", monkeypatch)
    book_id = _book(here)
    file = tmp_path / "two"
    assert main(["project", "export", "book", book_id, str(file)]) == ExitCode.OK
    assert (tmp_path / "two.voxproj").is_file()

    _data(tmp_path, "there", monkeypatch)
    capsys.readouterr()
    assert (
        main(["--json", "project", "import", str(tmp_path / "two.voxproj")])
        == ExitCode.OK
    )
    opened = json.loads(capsys.readouterr().out)
    body = opened.get("data", opened)
    assert body["kind"] == "book"
    assert body["voices_created"] == 1


def test_an_unknown_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _data(tmp_path, "here", monkeypatch)
    code = main(["project", "export", "dub", "nope", str(tmp_path / "x.voxproj")])
    assert code == ExitCode.NOT_FOUND


def test_a_file_that_is_not_a_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _data(tmp_path, "here", monkeypatch)
    bad = tmp_path / "bad.voxproj"
    bad.write_text("not a zip")
    assert main(["project", "import", str(bad)]) == ExitCode.FAILURE
    assert "not a valid zip" in capsys.readouterr().err
