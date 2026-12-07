"""Request and response shapes for books and batches (ADR-026)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from voxforge_core.longform.batches import BatchStatus
from voxforge_core.longform.store import BookRecord, missing_cast

__all__ = [
    "BatchCreate",
    "BatchItemRead",
    "BatchRead",
    "BookCreate",
    "BookRead",
    "BookSummary",
    "CastWrite",
    "ChapterMark",
    "ChapterRead",
    "RenderQueued",
    "ScriptWrite",
]


class BookCreate(BaseModel):
    """Import a file the backend can read: EPUB, PDF, Markdown or a script."""

    source_path: str = Field(min_length=1)
    #: Speaker name → voice profile id. More can be set later.
    cast: dict[str, str] = Field(default_factory=dict)
    #: Spec §6.2: on unless false *and* a reason is given.
    watermark: bool = True
    watermark_disabled_reason: str | None = None


class ChapterRead(BaseModel):
    """One chapter, summarised for the chapter tree."""

    title: str
    paragraphs: int
    speakers: list[str]


class ChapterMark(BaseModel):
    """Where a chapter starts in the exported audiobook."""

    title: str
    start_seconds: float


class BookSummary(BaseModel):
    """A book in a list."""

    id: str
    title: str
    author: str
    source_kind: str
    source_label: str
    chapter_count: int
    paragraph_count: int
    speakers: list[str]
    cast: dict[str, str]
    #: Speakers with no voice yet: a render is refused until this is empty.
    missing_cast: list[str]
    notes: list[str]
    has_cover: bool
    export_ready: bool
    watermark: bool
    last_job_id: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, record: BookRecord) -> BookSummary:
        """From a stored book."""
        book = record.book
        return cls(
            id=record.id,
            title=book.title,
            author=book.author,
            source_kind=record.source_kind,
            source_label=record.source_label,
            chapter_count=len(book.chapters),
            paragraph_count=book.paragraph_count,
            speakers=book.speakers,
            cast=record.cast,
            missing_cast=missing_cast(book, record.cast),
            notes=record.notes,
            has_cover=record.cover_path is not None,
            export_ready=record.export_path is not None,
            watermark=record.watermark,
            last_job_id=record.last_job_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class BookRead(BookSummary):
    """One book with its script and chapter tree."""

    script: str
    chapters: list[ChapterRead]

    @classmethod
    def of(cls, record: BookRecord) -> BookRead:
        """From a stored book."""
        chapters = [
            ChapterRead(
                title=chapter.title,
                paragraphs=len(chapter.paragraphs),
                speakers=sorted({p.speaker for p in chapter.paragraphs}),
            )
            for chapter in record.book.chapters
        ]
        return cls(
            **BookSummary.of(record).model_dump(),
            script=record.script,
            chapters=chapters,
        )


class ScriptWrite(BaseModel):
    """A whole new script for the book."""

    script: str = Field(min_length=1, max_length=50_000_000)


class CastWrite(BaseModel):
    """The whole cast: speaker name → voice profile id."""

    cast: dict[str, str]


class RenderQueued(BaseModel):
    """The render job queued, or the one already waiting."""

    job_id: str


class BatchCreate(BaseModel):
    """Import several files the backend can read, and render each."""

    source_paths: list[str] = Field(min_length=1, max_length=200)
    cast: dict[str, str]
    label: str | None = Field(default=None, max_length=255)


class BatchItemRead(BaseModel):
    """One file in a batch."""

    name: str
    book_id: str | None
    job_id: str | None
    state: str
    progress: float
    error: str | None


class BatchRead(BaseModel):
    """A batch and its items."""

    id: str
    label: str
    state: str
    progress: float
    created_at: datetime
    items: list[BatchItemRead]

    @classmethod
    def of(cls, status: BatchStatus) -> BatchRead:
        """From a batch's status."""
        return cls(
            id=status.id,
            label=status.label,
            state=status.state,
            progress=round(status.progress, 4),
            created_at=status.created_at,
            items=[
                BatchItemRead(
                    name=item.name,
                    book_id=item.book_id,
                    job_id=item.job_id,
                    state=item.state,
                    progress=round(item.progress, 4),
                    error=item.error,
                )
                for item in status.items
            ],
        )
