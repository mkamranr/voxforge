"""A dub project as the ``redub`` and ``export`` jobs see it: one snapshot.

Each stage of a re-dub reads the project afresh, because an edit made while
a re-dub runs belongs to the next one, and a stage that worked from an older
stage's copy could undo it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.dubbing.track import Region
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import DubServices

__all__ = ["ProjectLine", "ProjectState", "load_project"]


@dataclass(frozen=True, slots=True)
class ProjectLine:
    """One line and what is stored about it."""

    index: int
    start_s: float
    end_s: float
    source_text: str
    literal: str | None
    adapted: str | None
    edited: bool
    speaker: str
    direction: dict[str, Any] | None
    translation_address: str | None
    speech_address: str | None
    fit_address: str | None
    fitted_path: str | None
    placed: Region | None

    @property
    def spoken(self) -> str:
        """What is said: the adapted text, else the literal, else the source."""
        return self.adapted or self.literal or self.source_text


@dataclass(frozen=True, slots=True)
class ProjectState:
    """One dub and its lines, in order."""

    id: str
    source_language: str | None
    target_language: str
    voice_profile_id: str | None
    duration_s: float
    track_path: str | None
    watermark: bool
    lines: list[ProjectLine]


def load_project(services: DubServices, context: JobContext) -> ProjectState:
    """Read the dub named in the job's request."""
    dub_id = str(context.request["dub_id"])
    with session_scope(services.db) as session:
        row = session.get(Dub, dub_id)
        if row is None:
            raise LookupError(f"dub {dub_id} no longer exists")
        lines = [
            ProjectLine(
                index=s.index,
                start_s=s.start_seconds,
                end_s=s.end_seconds,
                source_text=s.source_text,
                literal=s.literal_text,
                adapted=s.adapted_text,
                edited=s.edited,
                speaker=s.speaker,
                direction=json.loads(s.direction_json) if s.direction_json else None,
                translation_address=s.translation_address,
                speech_address=s.speech_address,
                fit_address=s.fit_address,
                fitted_path=s.fitted_path,
                placed=(
                    Region(s.placed_frame, s.placed_frames)
                    if s.placed_frame is not None and s.placed_frames
                    else None
                ),
            )
            for s in row.segments
        ]
        return ProjectState(
            id=row.id,
            source_language=row.source_language,
            target_language=row.target_language,
            voice_profile_id=row.voice_profile_id,
            duration_s=float(row.duration_seconds or 0.0),
            track_path=row.track_path,
            watermark=row.watermark,
            lines=lines,
        )
