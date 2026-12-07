"""Batches of books (ADR-026)."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.jobs.kinds.narrate import KIND
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.batches import (
    MAX_BATCH_ITEMS,
    batch_status,
    list_batches,
    submit_batch,
)
from voxforge_core.longform.store import get_book

FILES = [
    ("one.txt", b"# A\n\nFirst book."),
    ("broken.voxscript", b"@ not a tag"),
    ("two.md", b"# B\n\nSecond book."),
]


def test_each_file_becomes_a_book_and_a_job(
    db: DbEngine, settings: Settings, profile: str
) -> None:
    jobs = JobStore(db)
    batch_id = submit_batch(
        db, jobs, settings.data_dir, FILES, cast={"narrator": profile}, label="Shelf"
    )
    status = batch_status(db, jobs, batch_id)
    assert status is not None
    assert status.label == "Shelf"
    assert [item.name for item in status.items] == [name for name, _ in FILES]

    one, broken, two = status.items
    assert broken.state == "refused" and broken.book_id is None
    assert "line 1" in (broken.error or "")
    for item in (one, two):
        assert item.state == JobState.QUEUED.value
        assert item.book_id is not None
        record = get_book(db, item.book_id)
        assert record is not None
        assert record.cast == {"narrator": profile}
        assert record.last_job_id == item.job_id
        job = jobs.get(str(item.job_id))
        assert job is not None and job.kind == KIND
    assert status.state == "running"
    assert 0.0 < status.progress < 1.0  # the refused item counts as done
    assert [b.id for b in list_batches(db, jobs)] == [batch_id]


def test_the_batch_finishes_when_its_jobs_do(
    db: DbEngine, settings: Settings, profile: str
) -> None:
    jobs = JobStore(db)
    batch_id = submit_batch(
        db, jobs, settings.data_dir, FILES[:1], cast={"narrator": profile}
    )
    status = batch_status(db, jobs, batch_id)
    assert status is not None and status.label == "1 file(s)"
    job_id = str(status.items[0].job_id)
    claimed = jobs.claim_next(worker_pid=1)
    assert claimed is not None and claimed.id == job_id
    jobs.fail(job_id, "boom")
    finished = batch_status(db, jobs, batch_id)
    assert finished is not None
    assert (finished.state, finished.progress) == ("failed", 1.0)
    assert finished.items[0].error == "boom"


@pytest.mark.parametrize(
    ("files", "cast", "fragment"),
    [
        ([], {}, "at least one"),
        ([("a.txt", b"x")] * (MAX_BATCH_ITEMS + 1), {}, "at most"),
        ([("a.txt", b"x")], {"narrator": "nope"}, "no voice profile"),
    ],
)
def test_refusals_create_nothing(
    db: DbEngine,
    settings: Settings,
    files: list[tuple[str, bytes]],
    cast: dict[str, str],
    fragment: str,
) -> None:
    jobs = JobStore(db)
    with pytest.raises(ValueError, match=fragment):
        submit_batch(db, jobs, settings.data_dir, files, cast=cast)
    assert jobs.list_jobs() == []


def test_a_missing_batch(db: DbEngine) -> None:
    assert batch_status(db, JobStore(db), "nope") is None
