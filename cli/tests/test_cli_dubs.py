"""``voxforge dubs``: list, show and re-dub projects from a terminal."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_cli.__main__ import main
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.store import JobStore


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return engine


def _project(db: Engine, *, track: bool) -> str:
    with session_scope(db) as session:
        row = Dub(
            source_path="/media/clip.mp4",
            source_label="clip.mp4",
            target_language="de",
            track_path="/data/dubs/x/voice.wav" if track else None,
            export_stale=track,
        )
        session.add(row)
        session.flush()
        return row.id


def _json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    value = json.loads(capsys.readouterr().out)
    assert isinstance(value, dict)
    return value


def test_list_shows_each_project(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=True)

    assert main(["--json", "dubs", "list"]) == ExitCode.OK

    rows = _json(capsys)["dubs"]
    assert isinstance(rows, list)
    assert rows[0]["id"] == dub_id
    assert rows[0]["export_stale"] is True


def test_show_reports_the_redub_state(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=True)

    assert main(["--json", "dubs", "show", dub_id]) == ExitCode.OK

    body = _json(capsys)
    assert body["redub_pending"] is False
    assert body["export_stale"] is True


def test_redub_queues_one_job_and_joins_it_the_second_time(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=True)

    assert main(["--json", "dubs", "redub", dub_id]) == ExitCode.OK
    first = _json(capsys)["job_id"]
    assert main(["--json", "dubs", "redub", dub_id]) == ExitCode.OK
    second = _json(capsys)["job_id"]

    assert first == second
    job = JobStore(db).get(str(first))
    assert job is not None
    assert job.kind == "redub"


def test_a_project_with_no_track_cannot_be_redubbed(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=False)

    assert main(["--json", "dubs", "redub", dub_id]) == ExitCode.POLICY


def test_an_unknown_project_is_not_found(db: Engine) -> None:
    assert main(["--json", "dubs", "show", "nope"]) == ExitCode.NOT_FOUND
