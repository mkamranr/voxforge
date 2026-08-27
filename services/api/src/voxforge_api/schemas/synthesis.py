"""Request and response shapes for synthesis, takes, and detection."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

__all__ = [
    "DetectionRead",
    "SynthesizeRequest",
    "TakeRead",
]


class SynthesizeRequest(BaseModel):
    """One synthesis request."""

    profile_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=20000)

    watermark: bool = Field(
        default=True,
        description=(
            "On by default (spec §6.2). Setting this false requires "
            "watermark_disabled_reason, which is stored with the take."
        ),
    )
    watermark_disabled_reason: str | None = Field(
        default=None,
        description="Why the watermark was disabled. Logged, and kept forever.",
    )


class TakeRead(BaseModel):
    """A generated take."""

    id: str
    profile_id: str
    text: str
    engine_id: str
    engine_voice_id: str
    content_hash: str
    duration_seconds: float
    sample_rate: int
    watermark_scheme: str | None
    watermark_disabled_reason: str | None
    starred: bool
    created_at: datetime


class DetectionRead(BaseModel):
    """The detector's answer.

    A confidence and a threshold, not a verdict. ADR-009 explains why: a
    correlation score with a stated threshold is honest, and yes/no implies a
    certainty the method does not have.
    """

    detected: bool
    confidence: float
    threshold: float
    scheme: str
    frames_analysed: int
    inconclusive: bool = Field(
        description=(
            "Too little audio to say anything. Distinct from 'not detected', "
            "which is a claim."
        )
    )
