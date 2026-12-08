"""What an OpenAI speech request means in VoxForge's terms (ADR-027).

``model`` names an engine, ``voice`` names a profile, and ``instructions`` and
``speed`` become delivery settings through the ADR-024 compiler. Each refusal
names its parameter. Shared with the MCP tools (ADR-028), which take the same
voice names.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.engine import Engine as DbEngine

from voxforge_api.openai_compat.errors import invalid
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.directing.rules import compile_rules

__all__ = [
    "ASR_MODELS",
    "SPEED_RANGE",
    "TTS_MODELS",
    "VoiceChoice",
    "check_asr_model",
    "check_tts_model",
    "delivery_for",
    "list_profiles",
    "resolve_voice",
]

#: The Tier-0 engines by name, then OpenAI's model names as aliases for them.
#: An alias selects an engine, not a quality: ``tts-1-hd`` is ``tts-1``.
TTS_MODELS: Final = frozenset({"piper", "tts-1", "tts-1-hd", "gpt-4o-mini-tts"})
ASR_MODELS: Final = frozenset(
    {"whisper", "whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe"}
)
SPEED_RANGE: Final = (0.25, 4.0)
#: Where Piper's ``length_scale`` still produces speech, for ``speed`` at its
#: extremes combined with a note.
_LENGTH_SCALE_LIMITS: Final = (0.25, 4.0)


@dataclass(frozen=True, slots=True)
class VoiceChoice:
    """The profile a ``voice`` resolved to."""

    profile_id: str
    name: str
    engine_id: str
    settings: dict[str, object]


def check_tts_model(model: str) -> None:
    """Refuse a ``model`` that names no speech engine."""
    if model not in TTS_MODELS:
        raise invalid(
            "model",
            f"model {model!r} is not a speech model here; use one of "
            f"{', '.join(sorted(TTS_MODELS))}",
            code="model_not_found",
        )


def check_asr_model(model: str) -> None:
    """Refuse a ``model`` that names no transcription engine."""
    if model not in ASR_MODELS:
        raise invalid(
            "model",
            f"model {model!r} is not a transcription model here; use one of "
            f"{', '.join(sorted(ASR_MODELS))}",
            code="model_not_found",
        )


def list_profiles(db: DbEngine) -> list[VoiceProfile]:
    """Every profile, by name."""
    with session_scope(db) as session:
        profiles = list(
            session.scalars(select(VoiceProfile).order_by(VoiceProfile.name))
        )
        for profile in profiles:
            session.expunge(profile)
    return profiles


def _choice(profile: VoiceProfile) -> VoiceChoice:
    try:
        settings = json.loads(profile.settings_json or "{}")
    except json.JSONDecodeError:
        settings = {}
    return VoiceChoice(
        profile_id=profile.id,
        name=profile.name,
        engine_id=profile.engine_id,
        settings=settings if isinstance(settings, dict) else {},
    )


def resolve_voice(
    db: DbEngine, voice: str, aliases: dict[str, str], *, param: str = "voice"
) -> VoiceChoice:
    """The profile ``voice`` names: an alias, an id, or a name in any case.

    Nothing is substituted. An unknown name is refused with the names that
    exist, and OpenAI's built-in names are unknown unless aliased.
    """
    profiles = list_profiles(db)
    wanted = aliases.get(voice, aliases.get(voice.lower(), voice))
    for profile in profiles:
        if profile.id == wanted:
            return _choice(profile)
    named = [p for p in profiles if p.name.casefold() == wanted.casefold()]
    if len(named) == 1:
        return _choice(named[0])
    if len(named) > 1:
        raise invalid(
            param,
            f"{len(named)} voices are named {wanted!r}; use an id: "
            + ", ".join(p.id for p in named),
            code="ambiguous_voice",
        )
    available = ", ".join(p.name for p in profiles) or "none yet; create one first"
    raise invalid(
        param,
        f"there is no voice {voice!r}. Voices: {available}. OpenAI's built-in "
        "voice names are not mapped unless you add them to VOXFORGE_VOICE_ALIASES.",
        code="voice_not_found",
    )


def delivery_for(
    choice: VoiceChoice, *, speed: float, instructions: str | None
) -> dict[str, float] | None:
    """Engine settings for ``speed`` and ``instructions``, over the profile's.

    None when neither changes anything, so a plain request has the same
    content address as the same text through VoxForge's own route.
    """
    low, high = SPEED_RANGE
    if not low <= speed <= high:
        raise invalid("speed", f"speed must be between {low} and {high}, not {speed}")

    note_length: float | None = None
    noise: float | None = None
    if instructions and instructions.strip():
        direction = compile_rules(instructions)
        if direction.ignored or not direction.applied:
            unknown = ", ".join(direction.ignored) or instructions.strip()
            raise invalid(
                "instructions",
                f"these instructions mean nothing to the direction compiler: "
                f"{unknown}. It knows pace and energy words such as 'slower', "
                "'urgent', 'calm' (ADR-024).",
            )
        note_length = direction.length_scale
        noise = direction.noise_scale

    delivery: dict[str, float] = {}
    if note_length is not None or speed != 1.0:
        base = choice.settings.get("length_scale", 1.0)
        base_value = float(base) if isinstance(base, (int, float)) else 1.0
        length = base_value * (note_length or 1.0) / speed
        delivery["length_scale"] = round(
            min(max(length, _LENGTH_SCALE_LIMITS[0]), _LENGTH_SCALE_LIMITS[1]), 4
        )
    if noise is not None:
        delivery["noise_scale"] = noise
    return delivery or None
