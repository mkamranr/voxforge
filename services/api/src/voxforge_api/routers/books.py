"""Books: import, edit, cast, render and download (ADR-026).

A book is imported from a path the backend can read (the CLI's way, through
the media folder) or uploaded (the app's way). Either way the import runs
inside the request: it is text extraction, seconds at most, and a refusal
(a scanned PDF, DRM) is the 422 on the request that made it.

Rendering is a ``narrate`` job. It is refused here, before queueing, when a
speaker has no voice, so the user fixes the cast rather than finding a
failed job.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.books import (
    BookCreate,
    BookRead,
    BookSummary,
    CastWrite,
    ChapterMark,
    RenderQueued,
    ScriptWrite,
)
from voxforge_core.audio.provenance import manifest_path_for
from voxforge_core.jobs.kinds.narrate import enqueue_narrate
from voxforge_core.jobs.kinds.narrate.exporting import slug
from voxforge_core.longform.importers import (
    MAX_IMPORT_BYTES,
    Imported,
    ImportRefused,
    import_book,
    import_bytes,
)
from voxforge_core.longform.script import ScriptError
from voxforge_core.longform.store import (
    BookRecord,
    book_dir,
    clean_cast,
    create_book,
    delete_book,
    get_book,
    list_books,
    missing_cast,
    save_script,
    set_cast,
    set_last_job,
)

__all__ = ["router"]

router = APIRouter(prefix="/v1/books", tags=["books"])

_CHUNK = 1024 * 1024


def _book(resources: ResourcesDep, book_id: str) -> BookRecord:
    record = get_book(resources.db, book_id)
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such book")
    return record


def _store(
    resources: ResourcesDep,
    imported: Imported,
    label: str,
    *,
    cast: dict[str, str],
    watermark: bool,
    reason: str | None,
) -> BookRead:
    try:
        cleaned = clean_cast(resources.db, cast)
        book_id = create_book(
            resources.db,
            resources.settings.data_dir,
            imported,
            label,
            watermark=watermark,
            watermark_disabled_reason=reason,
        )
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    if cleaned:
        set_cast(resources.db, book_id, cleaned)
    return BookRead.of(_book(resources, book_id))


@router.post(
    "", status_code=status.HTTP_201_CREATED, summary="Import a book from a path"
)
@access(AccessClass.ADMINISTRATION)
def import_from_path(payload: BookCreate, resources: ResourcesDep) -> BookRead:
    """Import a file the backend can read."""
    path = Path(payload.source_path)
    try:
        imported = import_book(path)
    except ImportRefused as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    return _store(
        resources,
        imported,
        path.name,
        cast=payload.cast,
        watermark=payload.watermark,
        reason=payload.watermark_disabled_reason,
    )


@router.post(
    "/upload", status_code=status.HTTP_201_CREATED, summary="Import an uploaded book"
)
@access(AccessClass.CONSUMPTION)
async def import_upload(
    file: Annotated[UploadFile, File()],
    resources: ResourcesDep,
    watermark: Annotated[bool, Form()] = True,
    watermark_disabled_reason: Annotated[str | None, Form()] = None,
) -> BookRead:
    """Import an uploaded file, read into memory within the size cap."""
    name = Path(file.filename or "upload").name
    limit = min(MAX_IMPORT_BYTES, resources.settings.max_upload_bytes)
    data = bytearray()
    while chunk := await file.read(_CHUNK):
        data += chunk
        if len(data) > limit:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE, f"larger than the {limit} byte limit"
            )
    try:
        imported = import_bytes(bytes(data), name)
    except ImportRefused as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    return _store(
        resources,
        imported,
        name,
        cast={},
        watermark=watermark,
        reason=watermark_disabled_reason,
    )


@router.get("", summary="List books")
@access(AccessClass.CONSUMPTION)
def list_all(resources: ResourcesDep) -> list[BookSummary]:
    """Every book, newest first."""
    return [BookSummary.of(record) for record in list_books(resources.db)]


@router.get("/{book_id}", summary="Read a book")
@access(AccessClass.CONSUMPTION)
def read(book_id: str, resources: ResourcesDep) -> BookRead:
    """One book, with its script and chapter tree."""
    return BookRead.of(_book(resources, book_id))


@router.put("/{book_id}/script", summary="Replace a book's script", response_model=None)
@access(AccessClass.CONSUMPTION)
def write_script(
    book_id: str, payload: ScriptWrite, resources: ResourcesDep
) -> BookRead | JSONResponse:
    """Save a new script.

    A script that does not parse is refused with its line number, and the
    old one is kept.
    """
    try:
        record = save_script(resources.db, book_id, payload.script)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ScriptError as error:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": str(error),
                "line": error.line,
                "message": error.message,
            },
        )
    return BookRead.of(record)


@router.put("/{book_id}/cast", summary="Replace a book's cast")
@access(AccessClass.CONSUMPTION)
def write_cast(book_id: str, payload: CastWrite, resources: ResourcesDep) -> BookRead:
    """Give each speaker a voice profile."""
    try:
        record = set_cast(resources.db, book_id, payload.cast)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    return BookRead.of(record)


@router.post(
    "/{book_id}/render",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Render a book to .m4b",
)
@access(AccessClass.CONSUMPTION)
def render(book_id: str, resources: ResourcesDep) -> RenderQueued:
    """Queue a ``narrate`` job, or return the one already waiting."""
    record = _book(resources, book_id)
    missing = missing_cast(record.book, record.cast)
    if missing:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"no voice for {', '.join(missing)}: set the cast first",
        )
    job_id = enqueue_narrate(resources.require_jobs(), book_id)
    set_last_job(resources.db, book_id, job_id)
    return RenderQueued(job_id=job_id)


def _owned(resources: ResourcesDep, book_id: str, recorded: str | None) -> Path:
    """``recorded``, if it is a file inside the book's own directory."""
    if recorded is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not there yet")
    path = Path(recorded)
    home = book_dir(resources.settings.data_dir, book_id).resolve()
    if not path.resolve().is_relative_to(home) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the file is no longer there")
    return path


@router.get("/{book_id}/export", summary="Download the audiobook")
@access(AccessClass.CONSUMPTION)
def download(book_id: str, resources: ResourcesDep) -> FileResponse:
    """The ``.m4b`` the last render wrote."""
    record = _book(resources, book_id)
    path = _owned(resources, book_id, record.export_path)
    return FileResponse(
        path, media_type="audio/mp4", filename=f"{slug(record.book.title)}.m4b"
    )


@router.get("/{book_id}/export/provenance", summary="The audiobook's provenance")
@access(AccessClass.CONSUMPTION)
def provenance(book_id: str, resources: ResourcesDep) -> FileResponse:
    """Who and what spoke the book: every voice and its consent record."""
    record = _book(resources, book_id)
    path = _owned(resources, book_id, record.export_path)
    manifest = manifest_path_for(path)
    if not manifest.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no provenance manifest")
    return FileResponse(
        manifest,
        media_type="application/json",
        filename=f"{slug(record.book.title)}.m4b{manifest.name[len(path.name) :]}",
    )


@router.get("/{book_id}/export/chapters", summary="The audiobook's chapter marks")
@access(AccessClass.CONSUMPTION)
def chapter_marks(book_id: str, resources: ResourcesDep) -> list[ChapterMark]:
    """Where each chapter of the exported file starts, for a player to seek.

    Read from the export's own manifest, so the marks always describe the
    file that downloads, even after the script has been edited since.
    """
    record = _book(resources, book_id)
    path = _owned(resources, book_id, record.export_path)
    manifest = manifest_path_for(path)
    if not manifest.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no provenance manifest")
    book = json.loads(manifest.read_text(encoding="utf-8")).get("book", {})
    titles = book.get("chapters", [])
    starts = book.get("chapter_starts", [])
    return [
        ChapterMark(title=str(title), start_seconds=float(start))
        for title, start in zip(titles, starts, strict=False)
    ]


@router.get("/{book_id}/cover", summary="The book's cover image")
@access(AccessClass.CONSUMPTION)
def cover(book_id: str, resources: ResourcesDep) -> FileResponse:
    """The cover found at import, if there was one."""
    record = _book(resources, book_id)
    return FileResponse(_owned(resources, book_id, record.cover_path))


@router.delete(
    "/{book_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a book"
)
@access(AccessClass.ADMINISTRATION)
def delete(book_id: str, resources: ResourcesDep) -> Response:
    """Delete the book and everything rendered for it."""
    if not delete_book(resources.db, resources.settings.data_dir, book_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such book")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
