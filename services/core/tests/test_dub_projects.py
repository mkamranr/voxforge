"""Starting a dub: one function for the API and the CLI, refusing early."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.store import JobStore


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 64)
    return path


def test_writes_the_project_and_queues_its_stages(
    db: DbEngine, clip: Path, profile: str
) -> None:
    store = JobStore(db)

    dub_id, job_id = start_dub(
        db,
        store,
        DubOrder(source=clip, target_language="de", voice_profile_id=profile),
    )

    job = store.get(job_id)
    assert job is not None
    assert tuple(s.name for s in job.stages) == dub.STAGE_NAMES
    assert job.request["dub_id"] == dub_id
    assert job.request["watermark"] is True
    with session_scope(db) as session:
        row = session.get(Dub, dub_id)
        assert row is not None
        assert row.voice_profile_id == profile


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"source": Path("/nowhere/clip.mp4")}, FileNotFoundError),
        ({"voice_profile_id": "missing"}, LookupError),
        ({"watermark": False}, ValueError),
        ({"bed_level": 1.5}, ValueError),
    ],
)
def test_a_bad_order_is_refused_before_anything_is_written(
    db: DbEngine, clip: Path, changes: dict[str, object], error: type[Exception]
) -> None:
    fields: dict[str, object] = {"source": clip, "target_language": "de", **changes}

    with pytest.raises(error):
        start_dub(db, JobStore(db), DubOrder(**fields))  # type: ignore[arg-type]

    with session_scope(db) as session:
        assert session.query(Dub).count() == 0


def test_the_definition_and_the_queued_names_agree() -> None:
    from typing import Any, cast

    nothing = cast(Any, None)
    built = dub.definition(dub.DubServices(nothing, nothing, nothing))
    assert tuple(s.name for s in built.stages) == dub.STAGE_NAMES
