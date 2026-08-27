"""Request and response shapes for transcription and cleanup."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from voxforge_core.cleanup.endpoint import EndpointTier

__all__ = [
    "CleanupConfigRead",
    "CleanupConfigWrite",
    "DiscoveredServer",
    "TranscribeRequest",
    "TranscriptRead",
]


class TranscribeRequest(BaseModel):
    """Transcribe a file already on disk."""

    audio_path: str = Field(min_length=1)
    model_key: str = "base"
    language: str | None = Field(
        default=None, description="BCP-47 tag to force, or omit to detect."
    )
    word_timestamps: bool = True
    vad: bool = Field(
        default=True,
        description=(
            "Voice-activity filtering. On by default: Whisper produces "
            "confident sentences over silence, and this reduces it."
        ),
    )
    cleanup: bool = Field(
        default=True, description="Apply the rules pass. Never sends anything anywhere."
    )


class TranscriptRead(BaseModel):
    """A stored transcript."""

    id: str
    source_label: str
    engine_id: str
    model_key: str
    language: str
    language_probability: float
    duration_seconds: float
    #: Exactly what the engine produced. Never overwritten.
    text: str
    cleaned_text: str | None
    cleanup_applied: str | None
    segment_count: int
    #: Segments whose confidence suggests the model was hallucinating over
    #: non-speech. Flagged, not removed — see the transcription service.
    suspect_segments: list[int]
    created_at: datetime


class CleanupConfigRead(BaseModel):
    """Cleanup settings, as shown to a client.

    The API key is never returned — only whether one is stored. A settings
    screen does not need the secret to render, and an endpoint that hands it
    back is one more place it can leak.
    """

    enabled: bool
    base_url: str | None
    model: str | None
    has_api_key: bool
    tier: EndpointTier | None
    #: The sentence the user is shown before agreeing. Rendered server-side so
    #: the wording cannot drift between clients.
    tier_description: str | None
    remove_fillers: bool
    replacements: dict[str, str]


class CleanupConfigWrite(BaseModel):
    """Updating cleanup settings."""

    enabled: bool = False
    base_url: str | None = None
    model: str | None = None
    #: Write-only. Omit to leave a stored key untouched; pass "" to clear it.
    api_key: str | None = None
    remove_fillers: bool = True
    replacements: dict[str, str] = Field(default_factory=dict)
    #: Must be true to enable a non-local endpoint. The server refuses
    #: otherwise, so the acknowledgement cannot be skipped by a client that
    #: does not render it.
    acknowledged: bool = False


class DiscoveredServer(BaseModel):
    """A local OpenAI-compatible server found by probing."""

    name: str
    base_url: str
    models: list[str]
