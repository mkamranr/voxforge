"""The M6 schema: dubbing projects and their segments.

Split from :mod:`voxforge_core.db.models` when M6 outgrew the file. The two
tables keep their names, so no migration was needed for the move itself.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from voxforge_core.db.base import Base, UtcDateTime

__all__ = ["Dub", "DubSegment"]


def _new_id() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Dub(Base):
    """One dubbing project: a source file, a target language, and its settings.

    Separation defaults to **off**. ADR-020 put it there after measurement --
    13.9 minutes for a 10-minute video on the reference machine, against a
    10-minute budget for the whole dub -- so the column's default is the
    amended decision rather than the original one.
    """

    __tablename__ = "dub"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)

    #: Provenance, not a handle. The file may be gone when someone looks.
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_label: Mapped[str] = mapped_column(String(255), nullable=False)

    #: Null while undetected. The engine fills it during transcription.
    source_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_language: Mapped[str] = mapped_column(String(16), nullable=False)

    #: Unknown until stage 1 probes the file, so nullable rather than a
    #: placeholder zero. The check constraint still holds: SQL checks fail only
    #: on FALSE, and ``NULL > 0`` is NULL.
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    #: Whether to split stems before dubbing. Off by default (ADR-020).
    separate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: How much of the original bed survives the remix. 1.0 keeps it at its
    #: original level, which is what spec §3 asks for.
    bed_level: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    #: The voice the dub speaks in. Null makes a subtitles-only dub: stages
    #: 7 to 9 record that they were skipped. Set null rather than cascading
    #: when the profile is deleted, so the project and its text survive.
    voice_profile_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("voice_profile.id", ondelete="SET NULL"),
        nullable=True,
    )
    #: The muxed video, once stage 9 has written it. Null until then.
    output_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )

    segments: Mapped[list[DubSegment]] = relationship(
        back_populates="dub",
        cascade="all, delete-orphan",
        order_by="DubSegment.index",
    )

    __table_args__ = (
        Index("ix_dub_created", "created_at"),
        CheckConstraint("duration_seconds > 0", name="ck_dub_duration_positive"),
        CheckConstraint(
            "bed_level >= 0.0 AND bed_level <= 1.0", name="ck_dub_bed_level_range"
        ),
    )


class DubSegment(Base):
    """One line of a dub, from source text through to its rendered take.

    Rows rather than a JSON column, which is the change the ``Transcript``
    docstring anticipated. Gap G1's incremental re-dub finds the one segment
    whose inputs changed by looking it up on ``content_address``, and an
    address that cannot be indexed is not an address.

    The three translation columns are the three-column review UI: what was
    said, what the local engine made of it, and what the optional chain
    adapted it into. ``critique`` and ``adapted`` stay null when no endpoint
    was configured, which the interface reports as unavailable rather than
    empty (ADR-019).
    """

    __tablename__ = "dub_segment"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    dub_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("dub.id", ondelete="CASCADE"), nullable=False
    )

    #: Position in the dub. Identity within the project, hence the unique
    #: constraint: a duplicate makes the timeline ambiguous.
    index: Mapped[int] = mapped_column(Integer, nullable=False)

    start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    end_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    literal_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    critique: Mapped[str | None] = mapped_column(Text, nullable=True)
    adapted_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: A constant until M7 adds diarization. Present now because adding it
    #: later would mean migrating every project (ADR-020).
    speaker: Mapped[str] = mapped_column(
        String(64), nullable=False, default="speaker-1"
    )

    #: What M7 regenerates against. Hash of the inputs that produced this line.
    content_address: Mapped[str] = mapped_column(String(64), nullable=False)

    #: The rendered audio, once stage 7 has produced one.
    take_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("take.id"), nullable=True
    )
    #: Duration after the fit stage stretched it. Null until then.
    fitted_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    #: True once a human changed the text. Protects an edit from being
    #: overwritten by a re-run that would otherwise regenerate it.
    edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    dub: Mapped[Dub] = relationship(back_populates="segments")

    __table_args__ = (
        UniqueConstraint("dub_id", "index", name="uq_dub_segment_index"),
        Index("ix_dub_segment_address", "content_address"),
        CheckConstraint(
            "end_seconds >= start_seconds", name="ck_dub_segment_span_forward"
        ),
    )
