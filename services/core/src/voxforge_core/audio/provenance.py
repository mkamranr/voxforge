"""Provenance manifests for exported audio.

Spec section 6.4: "C2PA-style sidecar manifest on export: engine, model
version, timestamp, watermark status, consent class."

C2PA-*style*, and the difference matters enough to say twice. A real C2PA
credential is cryptographically signed and verifiable by a third party. This is
an unsigned JSON sidecar: it records what was done, and anyone can edit or
delete it. It is documentation, not evidence, and the manifest says so in its
own text so that a file separated from this codebase still carries the caveat.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from voxforge_core.consent import ConsentClass

__all__ = ["MANIFEST_SUFFIX", "ProvenanceManifest", "read_manifest", "write_manifest"]

MANIFEST_SUFFIX = ".voxforge.json"

_DISCLAIMER = (
    "This sidecar is unsigned and records what VoxForge did. It is not a "
    "cryptographic credential: it can be edited or removed, and its absence "
    "does not prove audio was not generated. Verify the embedded watermark "
    "instead."
)


@dataclass(frozen=True, slots=True)
class ProvenanceManifest:
    """What produced a piece of audio."""

    engine_id: str
    engine_voice_id: str
    #: Content hash of the weights, so "which model version" has a real answer.
    model_hash: str
    consent_class: ConsentClass
    consent_reference: str | None
    #: Scheme name, or None when watermarking was explicitly disabled.
    watermark_scheme: str | None
    watermark_disabled_reason: str | None
    created_at: datetime
    sample_rate: int
    duration_seconds: float
    application_version: str

    def to_dict(self) -> dict[str, object]:
        """Serialise, with the disclaimer travelling alongside the facts."""
        return {
            "$schema": "https://voxforge.app/schemas/provenance/1",
            "version": 1,
            "disclaimer": _DISCLAIMER,
            "generator": {
                "application": "VoxForge",
                "application_version": self.application_version,
                "engine": self.engine_id,
                "voice": self.engine_voice_id,
                "model_hash": self.model_hash,
            },
            "consent": {
                "class": self.consent_class.value,
                "reference": self.consent_reference,
            },
            "watermark": {
                "present": self.watermark_scheme is not None,
                "scheme": self.watermark_scheme,
                "disabled_reason": self.watermark_disabled_reason,
            },
            "audio": {
                "sample_rate": self.sample_rate,
                "duration_seconds": round(self.duration_seconds, 3),
            },
            "created_at": self.created_at.astimezone(UTC).isoformat(),
        }


def manifest_path_for(audio_path: Path) -> Path:
    """Where the sidecar for a given audio file lives."""
    return audio_path.with_name(audio_path.name + MANIFEST_SUFFIX)


def write_manifest(audio_path: Path, manifest: ProvenanceManifest) -> Path:
    """Write the sidecar beside its audio, returning the path."""
    path = manifest_path_for(audio_path)
    path.write_text(
        json.dumps(manifest.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def read_manifest(audio_path: Path) -> dict[str, object] | None:
    """Read a sidecar, or ``None`` if there is not one.

    Returns the raw mapping rather than a parsed object: a manifest written by
    a future version may carry fields this one does not model, and discarding
    them while reading would be worse than handing them on.
    """
    path = manifest_path_for(audio_path)
    if not path.is_file():
        return None
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else None
