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
from voxforge_core.db.dubs import Dub, DubSegment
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


def _lines(db: Engine, dub_id: str, speakers: list[str]) -> None:
    with session_scope(db) as session:
        for index, speaker in enumerate(speakers):
            session.add(
                DubSegment(
                    dub_id=dub_id,
                    index=index,
                    start_seconds=2.0 * index,
                    end_seconds=2.0 * index + 1.5,
                    source_text=f"line {index}",
                    content_address=f"{index:064d}",
                    speaker=speaker,
                )
            )


def test_speakers_lists_each_with_their_speech_time(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=True)
    _lines(db, dub_id, ["speaker-1", "speaker-2", "speaker-1"])

    assert main(["--json", "dubs", "speakers", dub_id]) == ExitCode.OK

    rows = _json(capsys)["speakers"]
    assert isinstance(rows, list)
    assert [(r["speaker"], r["lines"], r["speech_s"]) for r in rows] == [
        ("speaker-1", 2, 3.0),
        ("speaker-2", 1, 1.5),
    ]


def test_merge_speaker_moves_their_lines(
    db: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    dub_id = _project(db, track=True)
    _lines(db, dub_id, ["speaker-1", "speaker-2", "speaker-2"])

    code = main(
        ["--json", "dubs", "merge-speaker", dub_id, "speaker-2", "--into", "speaker-1"]
    )

    assert code == ExitCode.OK
    assert _json(capsys)["lines_moved"] == 2
    with session_scope(db) as session:
        assert {s.speaker for s in session.query(DubSegment)} == {"speaker-1"}


def test_merge_speaker_into_a_stranger_is_not_found(db: Engine) -> None:
    dub_id = _project(db, track=True)
    _lines(db, dub_id, ["speaker-1"])

    code = main(["dubs", "merge-speaker", dub_id, "speaker-1", "--into", "speaker-5"])

    assert code == ExitCode.NOT_FOUND
