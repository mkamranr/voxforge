"""A dub as ``project.json``, and back (ADR-030).

The shape is this module's, not the tables': each field below is named on
purpose, so a schema change does not silently change the file format. Paths
on the exporting machine are never written; the importer rebuilds them under
the new project's directory. Takes are not carried (a take is its own file);
the speech, fit and placement addresses are, and they are what decides
whether a line needs rendering again.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from sqlalchemy.orm import Session

from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker

__all__ = ["dub_from_project", "dub_to_project", "dub_voice_ids"]

DUB_FIELDS: Final = (
    "source_label",
    "source_language",
    "target_language",
    "duration_seconds",
    "separate",
    "bed_level",
    "watermark",
    "watermark_disabled_reason",
    "has_video",
    "speakers_requested",
    "diarization",
    "track_version",
)
SEGMENT_FIELDS: Final = (
    "index",
    "start_seconds",
    "end_seconds",
    "source_text",
    "literal_text",
    "critique",
    "adapted_text",
    "speaker",
    "content_address",
    "fitted_seconds",
    "edited",
    "direction",
    "direction_json",
    "translation_address",
    "speech_address",
    "fit_address",
    "placed_frame",
    "placed_frames",
)


def _relative(path: str | None, root: Path) -> str | None:
    """``path`` relative to the project directory, if it is inside it."""
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def dub_voice_ids(dub: Dub) -> set[str]:
    """Every profile the dub speaks with."""
    ids = {speaker.voice_profile_id for speaker in dub.speakers}
    if dub.voice_profile_id:
        ids.add(dub.voice_profile_id)
    ids.update(json.loads(dub.voice_pool or "[]"))
    return ids


def dub_to_project(dub: Dub, root: Path, media: str | None) -> dict[str, Any]:
    """The stored form of ``dub``; ``media`` is its source's entry name."""
    return {
        "dub": {name: getattr(dub, name) for name in DUB_FIELDS}
        | {
            "voice_profile_id": dub.voice_profile_id,
            "voice_pool": json.loads(dub.voice_pool or "[]"),
            "source_media": media,
            "source_name": Path(dub.source_path).name,
        },
        "segments": [
            {name: getattr(segment, name) for name in SEGMENT_FIELDS}
            | {"fitted_file": _relative(segment.fitted_path, root)}
            for segment in sorted(dub.segments, key=lambda s: s.index)
        ],
        "speakers": [
            {"speaker": s.speaker, "voice_profile_id": s.voice_profile_id}
            for s in sorted(dub.speakers, key=lambda s: s.speaker)
        ],
    }


def _voice(mapping: Mapping[str, str], old: str | None) -> str | None:
    if old is None:
        return None
    if old not in mapping:
        raise ValueError(f"the project names voice {old}, which it does not carry")
    return mapping[old]


def dub_from_project(
    session: Session,
    data: Mapping[str, Any],
    voices: Mapping[str, str],
    root_for: Any,
    source_path: Path | None,
) -> str:
    """Create the dub; ``root_for(dub_id)`` is where its files will go."""
    stored = data["dub"]
    dub = Dub(
        **{name: stored.get(name) for name in DUB_FIELDS if name in stored},
        source_path=str(source_path) if source_path else str(stored["source_name"]),
        voice_profile_id=_voice(voices, stored.get("voice_profile_id")),
        voice_pool=json.dumps([_voice(voices, v) for v in stored.get("voice_pool", [])])
        if stored.get("voice_pool")
        else None,
        # The voice track and the export are rebuilt from the pieces.
        export_stale=True,
    )
    session.add(dub)
    session.flush()
    root: Path = root_for(dub.id)
    for line in sorted(data.get("segments", []), key=lambda s: int(s["index"])):
        fitted = line.get("fitted_file")
        session.add(
            DubSegment(
                dub_id=dub.id,
                **{name: line.get(name) for name in SEGMENT_FIELDS if name in line},
                fitted_path=str(root / fitted) if fitted else None,
            )
        )
    for speaker in data.get("speakers", []):
        session.add(
            DubSpeaker(
                dub_id=dub.id,
                speaker=str(speaker["speaker"]),
                voice_profile_id=_voice(voices, speaker["voice_profile_id"]),
            )
        )
    session.flush()
    return dub.id
