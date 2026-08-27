"""`voxforge jobs` -- listing, showing, and replaying a timeline.

These read the database directly, as the command does. That is the property
worth protecting: the moment someone reaches for this is the moment the backend
is misbehaving, and a diagnostic tool that needs a healthy server is a tool
that stops working exactly when it is wanted.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxforge_cli.__main__ import main
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.store import JobStore

STAGES = (StageSpec("plan"), StageSpec("render", 3), StageSpec("assemble"))


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never the developer's real ~/.voxforge."""
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def store(tmp_path: Path) -> JobStore:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return JobStore(engine)


def half_finished(store: JobStore) -> str:
    """A job that got two sentences into a three-sentence render, then died."""
    job_id = store.create("synthesize", {"text": "Hello."}, STAGES)
    store.claim_next(worker_pid=1)
    store.stages.begin(job_id, 0)
    store.stages.complete(job_id, 0, {"sentences": 3})
    store.stages.begin(job_id, 1, items_total=3)
    store.stages.progress(job_id, 1, 2, message="sentence 2")
    store.fail(job_id, "stage 1 (render) failed: engine died")
    return job_id


def json_of(capsys: pytest.CaptureFixture[str]) -> object:
    return json.loads(capsys.readouterr().out)


# -- list ---------------------------------------------------------------------


def test_an_empty_queue_lists_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["jobs", "list"]) == ExitCode.OK
    assert "(none)" in capsys.readouterr().out


def test_the_listing_reports_real_progress(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The bug found by running it: a listed job showed 0% however far along.

    ``list_jobs`` omits stages to avoid a query per job, so ``progress`` had
    nothing to compute from and fell back to zero -- a wrong number, which is
    worse than no number. It now comes from one aggregate query.
    """
    half_finished(store)

    assert main(["jobs", "list"]) == ExitCode.OK

    output = capsys.readouterr().out
    assert "56%" in output, output
    assert "synthesize" in output


def test_the_listing_can_filter_by_state(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    half_finished(store)
    store.create("synthesize", {"text": "Waiting."}, STAGES)

    assert main(["jobs", "list", "--state", "queued"]) == ExitCode.OK
    listed = capsys.readouterr().out
    assert listed.count("synthesize") == 1


def test_json_carries_the_whole_id(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """A machine feeds this straight back into `jobs show`.

    The human table truncates to keep the column narrow; JSON must not, or the
    obvious pipeline silently breaks.
    """
    job_id = half_finished(store)

    assert main(["--json", "jobs", "list"]) == ExitCode.OK

    rows = json_of(capsys)
    assert isinstance(rows, list)
    assert rows[0]["id"] == job_id


def test_the_human_table_truncates_the_id(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = half_finished(store)

    main(["jobs", "list"])

    output = capsys.readouterr().out
    assert job_id[:12] in output
    assert job_id not in output


# -- show ---------------------------------------------------------------------


def test_show_lists_every_stage_and_its_counter(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = half_finished(store)

    assert main(["jobs", "show", job_id]) == ExitCode.FAILURE

    output = capsys.readouterr().out
    assert "plan" in output
    assert "2/3" in output, "the within-stage counter is the point of resume"
    assert "assemble" in output


def test_a_failed_job_exits_non_zero(store: JobStore) -> None:
    """So `voxforge jobs show X && deploy` behaves as anyone would expect."""
    assert main(["jobs", "show", half_finished(store)]) == ExitCode.FAILURE


def test_a_succeeded_job_exits_zero(store: JobStore) -> None:
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    store.succeed(job_id, {"take_id": "t1"})

    assert main(["jobs", "show", job_id]) == ExitCode.OK


def test_an_unknown_job_is_not_found(store: JobStore) -> None:
    assert main(["jobs", "show", "nope"]) == ExitCode.NOT_FOUND
    assert main(["jobs", "events", "nope"]) == ExitCode.NOT_FOUND


def test_show_json_includes_the_result(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = store.create("synthesize", {}, STAGES)
    store.claim_next(worker_pid=1)
    store.succeed(job_id, {"take_id": "t1"})

    main(["--json", "jobs", "show", job_id])

    payload = json_of(capsys)
    assert isinstance(payload, dict)
    assert payload["result"] == {"take_id": "t1"}
    assert len(payload["stages"]) == 3


# -- events -------------------------------------------------------------------


def test_events_replay_the_whole_timeline(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = half_finished(store)

    assert main(["jobs", "events", job_id]) == ExitCode.OK

    output = capsys.readouterr().out
    assert "job.created" in output
    assert "stage.succeeded" in output
    assert "job.failed" in output
    assert "engine died" in output


def test_after_is_exclusive_and_defaults_to_everything(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """Matching the API. Sequence numbers start at zero, so the default is -1."""
    job_id = half_finished(store)

    main(["--json", "jobs", "events", job_id])
    everything = json_of(capsys)
    assert isinstance(everything, list)
    assert everything[0]["seq"] == "0"

    main(["--json", "jobs", "events", job_id, "--after", "3"])
    later = json_of(capsys)
    assert isinstance(later, list)
    assert [row["seq"] for row in later] == ["4", "5", "6"]


def test_progress_events_show_their_counter(
    store: JobStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The counter is the useful part of a progress line.

    A timeline is for reading, so the renderer picks the fields worth seeing
    rather than dumping the payload.
    """
    job_id = half_finished(store)

    main(["jobs", "events", job_id])

    assert "(2/3)" in capsys.readouterr().out
