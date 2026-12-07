"""Batches: several books submitted at once, with one progress (ADR-026).

A batch imports each file, creates a book, gives it the batch's cast, and
queues a ``narrate`` job for it. The jobs run one at a time like any other
(ADR-015); the batch is a row listing them, and its progress is theirs.

A file that cannot be imported does not stop the rest. It is recorded in the
batch with its reason, and counted as failed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.db.base import session_scope
from voxforge_core.db.books import Batch
from voxforge_core.jobs.kinds.narrate import enqueue_narrate
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.importers import ImportRefused, import_bytes
from voxforge_core.longform.store import (
    clean_cast,
    create_book,
    set_cast,
    set_last_job,
)

__all__ = [
    "BatchItem",
    "BatchStatus",
    "batch_status",
    "list_batches",
    "submit_batch",
]

#: The most files one batch takes. A library is several batches.
MAX_BATCH_ITEMS = 200


@dataclass(frozen=True, slots=True)
class BatchItem:
    """One file in a batch, and how it is going."""

    name: str
    book_id: str | None
    job_id: str | None
    state: str
    progress: float
    error: str | None = None


@dataclass(frozen=True, slots=True)
class BatchStatus:
    """A batch and its items."""

    id: str
    label: str
    created_at: datetime
    items: tuple[BatchItem, ...]

    @property
    def progress(self) -> float:
        """The items' mean progress; a refused item counts as finished."""
        if not self.items:
            return 1.0
        return sum(item.progress for item in self.items) / len(self.items)

    @property
    def state(self) -> str:
        """``running`` until every item is finished, then the outcome.

        ``succeeded`` only if every item did; ``failed`` if any failed, was
        cancelled or was refused at import.
        """
        finished = {"succeeded", "failed", "cancelled", "refused"}
        if any(item.state not in finished for item in self.items):
            return "running"
        ok = all(item.state == "succeeded" for item in self.items)
        return "succeeded" if ok else "failed"


def submit_batch(
    db: DbEngine,
    jobs: JobStore,
    data_dir: Path,
    files: Sequence[tuple[str, bytes | ImportRefused]],
    *,
    cast: Mapping[str, str],
    label: str | None = None,
) -> str:
    """Import ``files``, queue a render of each; return the batch's id.

    Each file is (name, bytes), or (name, the reason it could not be read)
    when the caller already knows: a path that is not there.

    The cast is checked once, up front: a voice that does not exist is the
    caller's mistake, not one file's, and is raised as ``ValueError``.
    """
    if not files:
        raise ValueError("a batch needs at least one file")
    if len(files) > MAX_BATCH_ITEMS:
        raise ValueError(f"a batch takes at most {MAX_BATCH_ITEMS} files")

    cleaned = clean_cast(db, cast)
    items: list[dict[str, str]] = []
    for name, data in files:
        try:
            if isinstance(data, ImportRefused):
                raise data
            imported = import_bytes(data, name)
        except ImportRefused as error:
            items.append({"name": name, "error": str(error)})
            continue
        book_id = create_book(db, data_dir, imported, name)
        set_cast(db, book_id, cleaned)
        job_id = enqueue_narrate(jobs, book_id)
        set_last_job(db, book_id, job_id)
        items.append({"name": name, "book_id": book_id, "job_id": job_id})

    with session_scope(db) as session:
        row = Batch(
            label=(label or f"{len(files)} file(s)")[:255],
            items_json=json.dumps(items),
        )
        session.add(row)
        session.flush()
        return row.id


def _status(row: Batch, jobs: JobStore) -> BatchStatus:
    items: list[BatchItem] = []
    for entry in json.loads(row.items_json or "[]"):
        if entry.get("error"):
            items.append(
                BatchItem(entry["name"], None, None, "refused", 1.0, entry["error"])
            )
            continue
        job = jobs.get(entry["job_id"])
        if job is None:  # pragma: no cover - jobs are not deleted
            items.append(
                BatchItem(
                    entry["name"], entry["book_id"], entry["job_id"], "failed", 1.0
                )
            )
            continue
        finished = job.state in {JobState.FAILED, JobState.CANCELLED}
        items.append(
            BatchItem(
                entry["name"],
                entry["book_id"],
                job.id,
                job.state.value,
                1.0 if finished else job.progress,
                job.error,
            )
        )
    return BatchStatus(row.id, row.label, row.created_at, tuple(items))


def batch_status(db: DbEngine, jobs: JobStore, batch_id: str) -> BatchStatus | None:
    """A batch and where each of its items has got to, or None."""
    with session_scope(db) as session:
        row = session.get(Batch, batch_id)
        if row is None:
            return None
        session.expunge(row)
    return _status(row, jobs)


def list_batches(db: DbEngine, jobs: JobStore, *, limit: int = 50) -> list[BatchStatus]:
    """Most recent first."""
    with session_scope(db) as session:
        rows = list(
            session.scalars(
                select(Batch).order_by(Batch.created_at.desc()).limit(limit)
            )
        )
        for row in rows:
            session.expunge(row)
    return [_status(row, jobs) for row in rows]
