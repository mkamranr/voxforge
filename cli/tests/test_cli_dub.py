"""``voxforge dub``: queue a dub from a terminal, and follow it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_cli.__main__ import main
from voxforge_cli.commands.dub import wait_for
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.state import JobState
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


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 64)
    return path


def _json(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    value = json.loads(capsys.readouterr().out)
    assert isinstance(value, dict)
    return value


class TestQueue:
    def test_queues_the_project_and_its_nine_stages(
        self, db: Engine, clip: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(["--json", "dub", str(clip), "--to", "de"])

        assert code == ExitCode.OK
        body = _json(capsys)
        job = JobStore(db).get(str(body["job_id"]))
        assert job is not None
        assert tuple(s.name for s in job.stages) == dub.STAGE_NAMES
        assert job.request["voice_profile_id"] is None
        with session_scope(db) as session:
            assert session.get(Dub, str(body["dub_id"])) is not None

    def test_a_voice_is_found_by_name(
        self, db: Engine, clip: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with session_scope(db) as session:
            profile = VoiceProfile(
                name="Thorsten",
                engine_id="piper",
                engine_voice_id="de_DE-thorsten-medium",
                consent_class=ConsentClass.SYNTHETIC,
            )
            session.add(profile)
            session.flush()
            profile_id = profile.id

        code = main(["--json", "dub", str(clip), "--to", "de", "--voice", "Thorsten"])

        assert code == ExitCode.OK
        job = JobStore(db).get(str(_json(capsys)["job_id"]))
        assert job is not None
        assert job.request["voice_profile_id"] == profile_id

    def test_carries_the_mix_settings(
        self, db: Engine, clip: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main(
            [
                "--json",
                "dub",
                str(clip),
                "--to",
                "fr",
                "--from",
                "en",
                "--separate",
                "--bed-level",
                "0.4",
            ]
        )
        job = JobStore(db).get(str(_json(capsys)["job_id"]))
        assert job is not None
        assert job.request["separate"] is True
        assert job.request["bed_level"] == 0.4
        assert job.request["source_language"] == "en"


class TestRefused:
    def test_an_unknown_voice(self, db: Engine, clip: Path) -> None:
        code = main(["dub", str(clip), "--to", "de", "--voice", "Nobody"])
        assert code == ExitCode.NOT_FOUND

    def test_a_missing_file(self, db: Engine, tmp_path: Path) -> None:
        code = main(["dub", str(tmp_path / "gone.mp4"), "--to", "de"])
        assert code == ExitCode.NOT_FOUND

    def test_an_unmarked_dub_without_a_reason(self, db: Engine, clip: Path) -> None:
        code = main(["dub", str(clip), "--to", "de", "--no-watermark"])
        assert code == ExitCode.POLICY
        with session_scope(db) as session:
            assert session.query(Dub).count() == 0, "refused before writing"


class TestWaitFor:
    def test_announces_each_stage_once_and_returns_when_done(
        self, db: Engine, clip: Path
    ) -> None:
        store = JobStore(db)
        job_id = store.create(
            dub.KIND,
            {"source_path": str(clip)},
            [StageSpec(name) for name in dub.STAGE_NAMES],
        )
        store.claim_next(worker_pid=1)
        store.stages.begin(job_id, 0)
        announced: list[str] = []
        ticks: list[float] = []

        def sleep(seconds: float) -> None:
            # The worker, between polls: finish stage 0, start 1, then succeed.
            ticks.append(seconds)
            if len(ticks) == 1:
                store.stages.complete(job_id, 0, {})
                store.stages.begin(job_id, 1)
            else:
                store.succeed(job_id, {"output_path": "/data/exports/x.mp4"})

        job = wait_for(store, job_id, on_stage=announced.append, sleep=sleep)

        assert job.state is JobState.SUCCEEDED
        assert announced == ["ingest", "demux"]
        assert len(ticks) == 2
