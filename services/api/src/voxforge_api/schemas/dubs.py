"""Request and response shapes for dubbing projects."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

__all__ = [
    "DubCreate",
    "DubCreated",
    "DubRead",
    "DubSummary",
    "SegmentEdit",
    "SegmentRead",
    "ViolationRead",
]


class DubCreate(BaseModel):
    """Start dubbing a file already on disk."""

    source_path: str = Field(min_length=1)
    target_language: str = Field(min_length=1)
    #: None to let the ASR engine detect it.
    source_language: str | None = None
    #: Off by default. ADR-020's amendment: on this reference machine
    #: separation alone costs more than the whole §2 budget.
    separate: bool = False
    #: How much of the original bed survives the remix, once there is one.
    bed_level: float = Field(default=1.0, ge=0.0, le=1.0)
    #: The voice profile that speaks the dub. None for subtitles only: the
    #: transcript and translation are still made, and nothing is voiced.
    voice_profile_id: str | None = None
    #: Spec §6.2: the dubbed voice is marked unless this is false *and* a
    #: reason is given. Stage 1 refuses false without one.
    watermark: bool = True
    watermark_disabled_reason: str | None = None

    @model_validator(mode="after")
    def _no_silent_unmarking(self) -> DubCreate:
        """Refuse an unmarked dub without a reason, before a job is queued."""
        if not self.watermark and not (self.watermark_disabled_reason or "").strip():
            raise ValueError(
                "watermarking can only be disabled with watermark_disabled_reason "
                "(spec §6.2)"
            )
        return self


class SegmentEdit(BaseModel):
    """Replace one segment's adapted text."""

    adapted_text: str = Field(min_length=1)

    @field_validator("adapted_text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Reject whitespace, which is deletion wearing an edit's clothes."""
        if not value.strip():
            raise ValueError("adapted_text cannot be blank")
        return value


class ViolationRead(BaseModel):
    """One broken subtitle rule, with the measurement that broke it."""

    code: str
    detail: str


class SegmentRead(BaseModel):
    """One line of a dub, at whatever stage the pipeline has reached."""

    index: int
    start_seconds: float
    end_seconds: float
    source_text: str
    #: Null until the translate stage runs.
    literal_text: str | None
    #: Null when no endpoint was configured. The interface shows that as
    #: unavailable rather than as an empty critique (ADR-019).
    critique: str | None
    adapted_text: str | None
    speaker: str
    edited: bool
    #: What would be synthesized: the adapted text, else the literal, else the
    #: source. Resolved here so every client agrees on it.
    text: str
    #: ``text`` wrapped for display. Computed rather than stored, so the rules
    #: live in one place and a stored copy cannot go stale against them.
    lines: list[str]
    #: Netflix-rule violations of the wrapped text, for the lint panel.
    violations: list[ViolationRead]


class DubSummary(BaseModel):
    """A dubbing project without its segments."""

    id: str
    source_label: str
    source_language: str | None
    target_language: str
    duration_seconds: float | None
    separate: bool
    bed_level: float
    voice_profile_id: str | None
    #: Set once stage 9 has written the dubbed file.
    output_path: str | None
    created_at: datetime
    segment_count: int


class DubRead(DubSummary):
    """A dubbing project and its segments."""

    segments: list[SegmentRead]


class DubCreated(BaseModel):
    """What a newly created project and its queued job are."""

    id: str
    job_id: str
    target_language: str
