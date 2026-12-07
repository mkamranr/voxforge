"""Request and response shapes for dubbing projects."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

__all__ = [
    "DirectionRead",
    "DubCreate",
    "DubCreated",
    "DubRead",
    "DubSummary",
    "SegmentEdit",
    "SegmentRead",
    "SpeakerMerge",
    "SpeakerRead",
    "SpeakerVoice",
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
    #: "auto" to detect the speakers (ADR-025), or how many there are. 1
    #: skips detection and every line is ``speaker-1``.
    speakers: Literal["auto"] | int = Field(default="auto")
    #: Voices handed to the speakers found, in order of first appearance,
    #: round-robin. The first is the dub's voice if ``voice_profile_id`` is
    #: unset.
    voice_pool: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("speakers")
    @classmethod
    def _a_sensible_count(cls, value: Literal["auto"] | int) -> Literal["auto"] | int:
        """Refuse a count the diarizer would refuse, before a job is queued."""
        if value != "auto" and not 1 <= value <= 20:
            raise ValueError("speakers must be 'auto' or between 1 and 20")
        return value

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
    """Change one line: its wording, its direction, or who speaks it.

    Every field is optional and only those sent are changed. Saving any of
    them queues a re-dub of the project once its track exists (ADR-023).
    """

    adapted_text: str | None = Field(default=None, min_length=1)
    #: A direction note in plain words (ADR-024). An empty string clears it.
    direction: str | None = Field(default=None, max_length=500)
    #: The speaker label. M8's diarization proposes them; a human decides.
    speaker: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("adapted_text")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        """Reject whitespace, which is deletion wearing an edit's clothes."""
        if value is not None and not value.strip():
            raise ValueError("adapted_text cannot be blank")
        return value

    @model_validator(mode="after")
    def _something(self) -> SegmentEdit:
        """An edit that changes nothing is a client bug worth a 422."""
        if (
            self.adapted_text is None
            and self.direction is None
            and self.speaker is None
        ):
            raise ValueError("send adapted_text, direction or speaker")
        return self


class DirectionRead(BaseModel):
    """What a direction note compiled to, and which parts took effect."""

    compiler: str
    rate: float | None
    length_scale: float | None
    noise_scale: float | None
    #: Reaches the translation only when the endpoint is configured.
    tone: str | None
    #: Stored for engines that take instructions (M11); unused before then.
    instruct: str | None
    applied: list[str]
    ignored: list[str]


class SpeakerRead(BaseModel):
    """One speaker label in a dub and the voice that speaks it."""

    speaker: str
    #: The voice this speaker was given, or None for the dub's own voice.
    voice_profile_id: str | None
    line_count: int
    #: Total length of their lines in the source (M8).
    speech_seconds: float = 0.0
    #: Their longest line, as a range of the source: play the source video
    #: there to hear who this is. None for a speaker with no lines.
    sample_start_seconds: float | None = None
    sample_end_seconds: float | None = None


class SpeakerMerge(BaseModel):
    """Relabel every line of one speaker as another (ADR-025)."""

    into: str = Field(min_length=1, max_length=64)


class SpeakerVoice(BaseModel):
    """Give a speaker a voice. None returns them to the dub's own voice."""

    voice_profile_id: str | None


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
    #: The direction note as written, and what it compiled to.
    direction: str | None = None
    direction_compiled: DirectionRead | None = None
    #: Set on the response to an edit: the re-dub that will apply it.
    redub_job_id: str | None = None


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
    #: Bumped by every write to the voice track; the preview is stale when
    #: this moves (ADR-023).
    track_version: int = 0
    #: True from a re-dub until the export after it finishes: the download
    #: does not yet have the latest edits.
    export_stale: bool = False
    #: What the dub asked for: "auto" or a count (M8).
    speakers_requested: str = "1"
    #: How many speakers diarization found. None when it did not run.
    speakers_found: int | None = None


class DubRead(DubSummary):
    """A dubbing project and its segments."""

    segments: list[SegmentRead]
    speakers: list[SpeakerRead] = Field(default_factory=list)
    #: A re-dub is queued or running.
    redub_pending: bool = False


class DubCreated(BaseModel):
    """What a newly created project and its queued job are."""

    id: str
    job_id: str
    target_language: str
