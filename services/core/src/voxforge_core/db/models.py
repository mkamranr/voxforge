"""The M2 schema: voice profiles, takes, and installed models.

Transcripts (M3) live here too. Dubs (M6) have their own module,
:mod:`voxforge_core.db.dubs`.

Two constraints here are load-bearing rather than defensive, and both come from
spec section 6:

- ``VoiceProfile.consent_class`` is **not nullable**. There is no code path that
  creates a profile without one, so no later migration has to invent a consent
  value for rows that predate the requirement. A nullable column would be a
  settings panel wearing a schema.
- ``Take.watermark_scheme`` is nullable only alongside
  ``watermark_disabled_reason``, and a check constraint ties them together.
  Unmarked audio may exist, but only with a recorded reason.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, UtcDateTime

__all__ = ["ModelInstall", "Take", "Transcript", "VoiceProfile"]

#: Rendered from the enum rather than typed out, so adding a consent class
#: cannot leave the database constraint behind.
_CONSENT_VALUES = ", ".join(f"'{member.value}'" for member in ConsentClass)


def _new_id() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class VoiceProfile(Base):
    """A voice the user has configured, with how they came by it.

    In M2 a profile names a fixed engine voice plus delivery settings. From M11,
    when cloning arrives, a cloned voice becomes a fourth kind of source without
    the shape of this table changing -- see the ADR-004 amendment.
    """

    __tablename__ = "voice_profile"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)

    engine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_voice_id: Mapped[str] = mapped_column(String(128), nullable=False)

    #: Spec section 6.1. Not nullable, by design.
    #:
    #: Two non-default Enum options, both load-bearing:
    #:
    #: - ``values_callable`` stores the member *value* (``documented_consent``)
    #:   rather than SQLAlchemy's default of the member *name*
    #:   (``DOCUMENTED_CONSENT``). Section 6.1 requires consent to be surfaced
    #:   in exports, and a screaming-snake identifier is not what belongs in a
    #:   user-facing export. It also means the check constraint below can be
    #:   written against the values the rest of the system uses.
    #:
    #: ``create_constraint`` stays off and the value check is written explicitly
    #: in ``__table_args__`` instead. SQLAlchemy's generated enum constraint is
    #: emitted in DDL but is invisible to Alembic's autogenerate comparison, so
    #: it would show as permanent drift -- and a drift check with a standing
    #: exception is a drift check nobody reads.
    consent_class: Mapped[ConsentClass] = mapped_column(
        Enum(
            ConsentClass,
            native_enum=False,
            length=32,
            values_callable=lambda enum: [member.value for member in enum],
            create_constraint=False,
        ),
        nullable=False,
    )
    #: Required for DOCUMENTED_CONSENT and LICENSED; see consent.requires_reference.
    consent_reference: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Engine-specific delivery settings, e.g. length scale and noise.
    settings_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    #: Set when the profile arrived in a ``.voxproj`` (ADR-030): the file's
    #: name and the exporting project's id. The consent record above is then
    #: the exporter's assertion, kept as recorded, not this user's.
    imported_from: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    takes: Mapped[list[Take]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("name", name="uq_voice_profile_name"),
        # Without this the column accepts any string: the enum would be advice
        # to the ORM and nothing at all to the database.
        CheckConstraint(
            f"consent_class IN ({_CONSENT_VALUES})",
            name="ck_voice_profile_consent_class",
        ),
        # Enforced in the database as well as in the service layer. A claim of
        # documented consent or a licence points at an external artifact; with
        # nothing pointing at it, the record is an assertion rather than
        # evidence.
        # SQLite's one-argument trim() strips spaces only, so a reference
        # consisting of a single tab would satisfy a naive length check. The
        # character set is spelled out: space, tab, LF, CR.
        #
        # SQLite-specific SQL in a constraint is acceptable here because
        # ADR-010 commits to SQLite; it is flagged so a future port notices.
        CheckConstraint(
            "consent_class NOT IN ('documented_consent', 'licensed') "
            "OR (consent_reference IS NOT NULL "
            "    AND length(trim(consent_reference, "
            "               char(32) || char(9) || char(10) || char(13))) > 0)",
            name="ck_voice_profile_consent_reference",
        ),
    )


class Take(Base):
    """One generation. Never overwritten.

    Spec section 3 makes every generation a take with non-destructive history,
    so this table is append-only in practice: regenerating produces a new row
    rather than mutating an existing one.
    """

    __tablename__ = "take"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    profile_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("voice_profile.id", ondelete="CASCADE"), nullable=False
    )

    text: Mapped[str] = mapped_column(Text, nullable=False)
    engine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_voice_id: Mapped[str] = mapped_column(String(128), nullable=False)

    #: Content address over text, voice, engine, and parameters. M7's
    #: incremental re-dub keys off exactly this, so it exists from the start.
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    audio_path: Mapped[str] = mapped_column(Text, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False)

    #: Scheme and version, per ADR-009, so a future stronger scheme is
    #: distinguishable rather than silently conflated with this one.
    watermark_scheme: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Populated only when the user explicitly disabled watermarking.
    watermark_disabled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    starred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )

    profile: Mapped[VoiceProfile] = relationship(back_populates="takes")

    __table_args__ = (
        Index("ix_take_profile_created", "profile_id", "created_at"),
        Index("ix_take_params_hash", "params_hash"),
        # Spec section 6.2: audio is watermarked, or the absence is accounted
        # for. Exactly one of the two columns is set, never neither.
        CheckConstraint(
            "(watermark_scheme IS NOT NULL AND watermark_disabled_reason IS NULL) "
            "OR (watermark_scheme IS NULL AND watermark_disabled_reason IS NOT NULL)",
            name="ck_take_watermark_accounted_for",
        ),
    )


class ModelInstall(Base):
    """A downloaded model in the content-addressed cache.

    Reference counted because spec section 4 requires safe eviction: two voice
    profiles can name the same weights, and deleting one must not pull the file
    out from under the other.
    """

    __tablename__ = "model_install"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    engine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model_key: Mapped[str] = mapped_column(String(128), nullable=False)

    #: SHA-256 of the weights. The cache is addressed by this, not by name.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    #: Recorded at download time and copied into NOTICE. Spec section 5 requires
    #: every model's licence to be known, not assumed from the engine's.
    license: Mapped[str] = mapped_column(String(120), nullable=False)

    ref_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    installed_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_model_install_content_hash"),
        Index("ix_model_install_engine_key", "engine_id", "model_key"),
        CheckConstraint("ref_count >= 0", name="ck_model_install_ref_count"),
    )


class Transcript(Base):
    """A transcription of one audio source.

    Segments and their word timings live in a JSON column rather than in their
    own table. That is a deliberate choice for M3: nothing yet joins against a
    segment, and a table with no join to serve is a table whose shape is being
    guessed at. M6's dubbing pipeline is what will need segments as rows --
    keyed by content address for gap G1's incremental re-dub -- and it will know
    the shape by then.
    """

    __tablename__ = "transcript"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)

    #: Where the audio came from. Kept for provenance, not for reading: the
    #: file may be gone by the time anyone looks at the transcript.
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_label: Mapped[str] = mapped_column(String(255), nullable=False)

    engine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model_key: Mapped[str] = mapped_column(String(128), nullable=False)

    #: Detected or forced BCP-47 tag, and the model's confidence in it.
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    language_probability: Mapped[float] = mapped_column(Float, nullable=False)

    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    #: The raw transcript, exactly as the engine produced it. Never overwritten
    #: by cleanup: ADR-014 requires that a cleanup step can never lose the
    #: original, so the cleaned version is a separate column.
    text: Mapped[str] = mapped_column(Text, nullable=False)
    cleaned_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Which cleanup ran, e.g. "rules" or "rules+endpoint". Null when none did.
    cleanup_applied: Mapped[str | None] = mapped_column(String(64), nullable=True)

    #: Segments with word timings, as produced by the engine.
    segments_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )

    __table_args__ = (
        Index("ix_transcript_created", "created_at"),
        # A transcript with no text is a failed run that should not have been
        # written. Enforced here because the alternative -- empty rows
        # accumulating from crashes -- is invisible until someone counts them.
        CheckConstraint("length(text) > 0", name="ck_transcript_text_not_empty"),
        CheckConstraint("duration_seconds > 0", name="ck_transcript_duration_positive"),
    )
