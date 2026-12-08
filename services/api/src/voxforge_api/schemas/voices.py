"""Request and response shapes for voice profiles."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from voxforge_core.consent import ConsentClass, requires_reference

__all__ = ["VoiceProfileCreate", "VoiceProfileRead", "VoiceProfileUpdate"]


class _ConsentMixin(BaseModel):
    consent_class: ConsentClass = Field(
        description=(
            "How the right to use this voice was established. Required: spec §6.1 "
            "puts consent in the data model, not in a settings panel."
        )
    )
    consent_reference: str | None = Field(
        default=None,
        description=(
            "Points at the artifact behind the claim -- a signed release, a "
            "licence grant. Required for documented_consent and licensed."
        ),
    )

    @model_validator(mode="after")
    def _reference_required_for_external_claims(self) -> _ConsentMixin:
        """Reject an external consent claim with nothing behind it.

        The database enforces this too. Doing it here as well means the user
        gets a field-level message rather than an integrity error, and the
        database constraint remains the thing that makes it true rather than
        merely usual.
        """
        if (
            requires_reference(self.consent_class)
            and not (self.consent_reference or "").strip()
        ):
            raise ValueError(
                f"consent_reference is required for {self.consent_class.value}: "
                "a claim about an external document needs to say which one"
            )
        return self


class VoiceProfileCreate(_ConsentMixin):
    """A new voice profile."""

    name: str = Field(min_length=1, max_length=120)
    engine_id: str = Field(min_length=1, max_length=64)
    engine_voice_id: str = Field(min_length=1, max_length=128)
    settings: dict[str, float] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _trim(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name cannot be blank")
        return trimmed


class VoiceProfileUpdate(BaseModel):
    """A partial update. Consent class is deliberately absent.

    Changing how a voice was obtained is not an edit, it is a different claim
    about a different provenance -- and every take already generated carries
    the old one in its manifest. Making it immutable keeps those manifests
    honest.
    """

    name: str | None = Field(default=None, min_length=1, max_length=120)
    settings: dict[str, float] | None = None
    consent_reference: str | None = None


class VoiceProfileRead(BaseModel):
    """A voice profile as returned to clients."""

    id: str
    name: str
    engine_id: str
    engine_voice_id: str
    consent_class: ConsentClass
    consent_reference: str | None
    settings: dict[str, float]
    #: The ``.voxproj`` it came from, when imported (ADR-030); its consent
    #: record is then the exporter's, kept as recorded.
    imported_from: str | None = None
    created_at: datetime
    updated_at: datetime
