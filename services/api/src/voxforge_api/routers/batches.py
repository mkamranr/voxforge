"""Batches: several books imported and rendered together (ADR-026)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.books import BatchCreate, BatchRead
from voxforge_core.longform.batches import batch_status, list_batches, submit_batch
from voxforge_core.longform.importers import MAX_IMPORT_BYTES, ImportRefused

__all__ = ["router"]

router = APIRouter(prefix="/v1/batches", tags=["books"])


def _read(path: Path) -> bytes | ImportRefused:
    """A file's bytes, or why it cannot be read.

    A missing or oversized file is one item's problem, not the batch's, so
    it becomes a refused item rather than a failed request.
    """
    if not path.is_file():
        return ImportRefused(f"{path.name} is not a file")
    if path.stat().st_size > MAX_IMPORT_BYTES:
        return ImportRefused(f"{path.name} is over {MAX_IMPORT_BYTES // 2**20} MB")
    return path.read_bytes()


@router.post("", status_code=status.HTTP_201_CREATED, summary="Submit a batch")
@access(AccessClass.ADMINISTRATION)
def create(payload: BatchCreate, resources: ResourcesDep) -> BatchRead:
    """Import each file, give each book the cast, and queue a render of each.

    A file that cannot be imported is recorded in the batch with its reason;
    the rest go ahead.
    """
    jobs = resources.require_jobs()
    files = [(Path(p).name, _read(Path(p))) for p in payload.source_paths]
    try:
        batch_id = submit_batch(
            resources.db,
            jobs,
            resources.settings.data_dir,
            files,
            cast=payload.cast,
            label=payload.label,
        )
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    found = batch_status(resources.db, jobs, batch_id)
    if found is None:  # pragma: no cover - written just above
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "batch vanished")
    return BatchRead.of(found)


@router.get("", summary="List batches")
@access(AccessClass.CONSUMPTION)
def list_all(resources: ResourcesDep) -> list[BatchRead]:
    """The most recent batches, newest first."""
    return [
        BatchRead.of(found)
        for found in list_batches(resources.db, resources.require_jobs())
    ]


@router.get("/{batch_id}", summary="Read a batch")
@access(AccessClass.CONSUMPTION)
def read(batch_id: str, resources: ResourcesDep) -> BatchRead:
    """A batch and where each of its books has got to."""
    found = batch_status(resources.db, resources.require_jobs(), batch_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such batch")
    return BatchRead.of(found)
