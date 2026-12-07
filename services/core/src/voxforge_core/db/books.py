"""The M9 schema: books and batches (ADR-026).

**A book is its script.** Chapters and paragraphs are parsed from the
``script`` column when read; there are no tables for them. Rendering finds
audio by content address, never by row, so rows would only duplicate the
script and need diffing after every edit.

A batch records the jobs it queued rather than adding a column to ``job``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, Index, String, Text
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column

from voxforge_core.db.base import Base, UtcDateTime

__all__ = ["Batch", "BookProject"]


def _new_id() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BookProject(Base):
    """One long-form project: a book, its cast, and its latest export."""

    __tablename__ = "book"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    #: Copied from the script's header on every save, for listing without a
    #: parse. The script is the truth.
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    #: ``epub``, ``pdf``, ``markdown`` or ``script``.
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The imported file's name. Provenance, not a handle.
    source_label: Mapped[str] = mapped_column(String(255), nullable=False)
    #: The whole book in the script dialect.
    script: Mapped[str] = mapped_column(Text, nullable=False)
    #: Speaker name → voice profile id, as JSON.
    cast_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    #: What the import skipped or guessed, as a JSON list of sentences.
    import_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Spec §6.2: on by default, off only with a recorded reason.
    watermark: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    watermark_disabled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: The last ``.m4b`` written, and the address of what it contains. A
    #: render whose address matches reuses the file.
    export_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    export_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: The ``narrate`` job last queued for this book.
    last_job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        Index("ix_book_created", "created_at"),
        CheckConstraint(
            "watermark OR watermark_disabled_reason IS NOT NULL",
            name="ck_book_watermark_reason",
        ),
    )


class Batch(Base):
    """Several books submitted together, and the jobs that render them."""

    __tablename__ = "batch"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    #: ``[{"name", "book_id", "job_id"}]`` as JSON, in submission order. An
    #: item refused at import has ``error`` instead of ids.
    items_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )

    __table_args__ = (Index("ix_batch_created", "created_at"),)
