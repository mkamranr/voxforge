"""Books in the database: create, read, edit the script and the cast (ADR-026).

The script is stored in canonical form (``render(parse(text))``), so what
the API returns after a save is what the job will read, and two saves of the
same book compare equal however the editor wrapped its lines.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.db.base import session_scope
from voxforge_core.db.books import BookProject
from voxforge_core.db.models import VoiceProfile
from voxforge_core.longform.book import SPEAKER_PATTERN, Book
from voxforge_core.longform.importers import Imported
from voxforge_core.longform.script import parse, render

__all__ = [
    "BookRecord",
    "book_dir",
    "clean_cast",
    "create_book",
    "delete_book",
    "get_book",
    "list_books",
    "missing_cast",
    "record_export",
    "save_script",
    "set_cast",
    "set_last_job",
]


@dataclass(frozen=True, slots=True)
class BookRecord:
    """A book row, detached, with its script parsed."""

    id: str
    book: Book
    script: str
    cast: dict[str, str]
    source_kind: str
    source_label: str
    notes: list[str]
    cover_path: str | None
    watermark: bool
    watermark_disabled_reason: str | None
    export_path: str | None
    export_address: str | None
    last_job_id: str | None
    created_at: datetime
    updated_at: datetime


def book_dir(data_dir: Path, book_id: str) -> Path:
    """Where one book keeps what it owns: cover, pieces, chapters, exports."""
    return data_dir / "books" / book_id


def _record(row: BookProject) -> BookRecord:
    return BookRecord(
        id=row.id,
        book=parse(row.script),
        script=row.script,
        cast=json.loads(row.cast_json or "{}"),
        source_kind=row.source_kind,
        source_label=row.source_label,
        notes=json.loads(row.import_notes or "[]"),
        cover_path=row.cover_path,
        watermark=row.watermark,
        watermark_disabled_reason=row.watermark_disabled_reason,
        export_path=row.export_path,
        export_address=row.export_address,
        last_job_id=row.last_job_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def create_book(
    db: DbEngine,
    data_dir: Path,
    imported: Imported,
    source_label: str,
    *,
    watermark: bool = True,
    watermark_disabled_reason: str | None = None,
) -> str:
    """Store an import as a new book; returns its id."""
    reason = (watermark_disabled_reason or "").strip() or None
    if not watermark and reason is None:
        raise ValueError(
            "watermarking can only be disabled with an explicit reason (spec §6.2)"
        )
    book = imported.book
    with session_scope(db) as session:
        row = BookProject(
            title=book.title[:255],
            author=book.author[:255],
            source_kind=imported.kind,
            source_label=source_label[:255],
            script=render(book),
            import_notes=json.dumps(imported.notes) if imported.notes else None,
            watermark=watermark,
            watermark_disabled_reason=None if watermark else reason,
        )
        session.add(row)
        session.flush()
        book_id = row.id
        if imported.cover is not None and imported.cover_suffix:
            cover = book_dir(data_dir, book_id) / f"cover{imported.cover_suffix}"
            cover.parent.mkdir(parents=True, exist_ok=True)
            cover.write_bytes(imported.cover)
            row.cover_path = str(cover)
    return book_id


def get_book(db: DbEngine, book_id: str) -> BookRecord | None:
    """One book, or None."""
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        return None if row is None else _record(row)


def list_books(db: DbEngine, *, limit: int = 100) -> list[BookRecord]:
    """Most recent first."""
    with session_scope(db) as session:
        rows = session.scalars(
            select(BookProject)
            .order_by(BookProject.created_at.desc())
            .limit(min(limit, 500))
        )
        return [_record(row) for row in rows]


def save_script(db: DbEngine, book_id: str, text: str) -> BookRecord:
    """Replace the book's script.

    Raises ``ScriptError`` and keeps the old one if the new one does not
    parse, and ``LookupError`` for no such book.
    """
    book = parse(text)
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        if row is None:
            raise LookupError(f"no book with id {book_id}")
        row.script = render(book)
        row.title = book.title[:255]
        row.author = book.author[:255]
        session.flush()
        return _record(row)


def clean_cast(db: DbEngine, cast: Mapping[str, str]) -> dict[str, str]:
    """``cast`` with its names lower-cased.

    Raises ``ValueError`` naming what is wrong: a name the script cannot
    hold, or a voice profile that does not exist.
    """
    cleaned: dict[str, str] = {}
    for name, profile_id in cast.items():
        key = name.strip().lower()
        if SPEAKER_PATTERN.fullmatch(key) is None:
            raise ValueError(f"'{name}' is not a speaker name (a-z, 0-9, - and _)")
        cleaned[key] = profile_id
    with session_scope(db) as session:
        unknown = sorted(
            {pid for pid in cleaned.values() if session.get(VoiceProfile, pid) is None}
        )
    if unknown:
        raise ValueError(f"no voice profile with id {', '.join(unknown)}")
    return cleaned


def set_cast(db: DbEngine, book_id: str, cast: Mapping[str, str]) -> BookRecord:
    """Replace the cast: speaker name → voice profile id.

    Names a script does not use yet are kept, so a cast can be set before the
    lines are written. Every profile must exist.
    """
    cleaned = clean_cast(db, cast)
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        if row is None:
            raise LookupError(f"no book with id {book_id}")
        row.cast_json = json.dumps(cleaned, sort_keys=True)
        session.flush()
        return _record(row)


def missing_cast(book: Book, cast: Mapping[str, str]) -> list[str]:
    """Speakers in ``book`` with no voice in ``cast``, narrator first."""
    return [speaker for speaker in book.speakers if speaker not in cast]


def set_last_job(db: DbEngine, book_id: str, job_id: str) -> None:
    """Remember the render job queued for ``book_id``."""
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        if row is not None:
            row.last_job_id = job_id


def record_export(db: DbEngine, book_id: str, path: Path, address: str) -> None:
    """Remember the ``.m4b`` the export stage wrote."""
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        if row is not None:
            row.export_path = str(path)
            row.export_address = address


def delete_book(db: DbEngine, data_dir: Path, book_id: str) -> bool:
    """Delete the row and everything under the book's directory."""
    with session_scope(db) as session:
        row = session.get(BookProject, book_id)
        if row is None:
            return False
        session.delete(row)
    shutil.rmtree(book_dir(data_dir, book_id), ignore_errors=True)
    return True
