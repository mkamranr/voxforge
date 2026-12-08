"""Voice profiles in a ``.voxproj``, with their consent (ADR-030, spec 6.1).

Exported: what the profile speaks with and its consent record, exactly.
Imported: a profile already here with the same engine voice, settings and
consent record is reused; anything else becomes a new profile marked
``imported_from``, its consent class and reference kept as recorded. The
importer never raises or lowers a consent class.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from voxforge_core.consent import ConsentClass, requires_reference
from voxforge_core.db.models import VoiceProfile

__all__ = ["export_voice", "import_voices"]


def _settings(profile: VoiceProfile) -> dict[str, Any]:
    try:
        loaded = json.loads(profile.settings_json or "{}")
    except json.JSONDecodeError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def export_voice(profile: VoiceProfile) -> dict[str, Any]:
    """The stored form of one profile."""
    return {
        "id": profile.id,
        "name": profile.name,
        "engine_id": profile.engine_id,
        "engine_voice_id": profile.engine_voice_id,
        "settings": _settings(profile),
        "consent": {
            "class": profile.consent_class.value,
            "reference": profile.consent_reference,
        },
        "imported_from": profile.imported_from,
    }


def _same(profile: VoiceProfile, voice: dict[str, Any]) -> bool:
    consent = voice["consent"]
    return (
        profile.engine_id == voice["engine_id"]
        and profile.engine_voice_id == voice["engine_voice_id"]
        and profile.consent_class.value == consent["class"]
        and (profile.consent_reference or None) == (consent.get("reference") or None)
        and _settings(profile) == voice.get("settings", {})
    )


def _checked(voice: dict[str, Any]) -> dict[str, Any]:
    """Refuse a voice entry that could not have been exported by VoxForge."""
    for key in ("id", "name", "engine_id", "engine_voice_id"):
        if not isinstance(voice.get(key), str) or not voice[key]:
            raise ValueError(f"a voice in the project has no {key}")
    consent = voice.get("consent")
    if not isinstance(consent, dict):
        raise ValueError(f"voice {voice['name']!r} has no consent record")
    try:
        kind = ConsentClass(str(consent.get("class")))
    except ValueError as error:
        raise ValueError(
            f"voice {voice['name']!r} has an unknown consent class"
        ) from error
    if requires_reference(kind) and not consent.get("reference"):
        raise ValueError(
            f"voice {voice['name']!r} is {kind.value} with no consent reference"
        )
    if not isinstance(voice.get("settings", {}), dict):
        raise ValueError(f"voice {voice['name']!r} has malformed settings")
    return voice


def import_voices(
    session: Session, voices: Iterable[dict[str, Any]], origin: str
) -> tuple[dict[str, str], int, int]:
    """Profiles for ``voices``: the old id to the local id, created, reused."""
    existing = list(session.scalars(select(VoiceProfile)))
    names = {profile.name for profile in existing}
    mapping: dict[str, str] = {}
    created = reused = 0
    for voice in sorted((_checked(v) for v in voices), key=lambda v: str(v["id"])):
        match = next((p for p in existing if _same(p, voice)), None)
        if match is not None:
            mapping[voice["id"]] = match.id
            reused += 1
            continue
        name = str(voice["name"])[:100]
        if name in names:
            name = f"{name} (imported)"
        consent = voice["consent"]
        profile = VoiceProfile(
            name=name,
            engine_id=voice["engine_id"],
            engine_voice_id=voice["engine_voice_id"],
            consent_class=ConsentClass(consent["class"]),
            consent_reference=consent.get("reference") or None,
            settings_json=json.dumps(voice.get("settings", {}), sort_keys=True),
            imported_from=origin[:500],
        )
        session.add(profile)
        session.flush()
        existing.append(profile)
        names.add(name)
        mapping[voice["id"]] = profile.id
        created += 1
    return mapping, created, reused
