"""Starting a dub: the project row and the job that fills it, together.

Shared by the API and the CLI. Two copies of this would be two places to
forget that the voice must exist, or that an unmarked dub needs a reason,
and the second copy would be found the day the two disagreed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine as DbEngine

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds.dub import KIND, STAGE_NAMES
from voxforge_core.jobs.kinds.dub.speaker_stage import parse_speakers
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.store import JobStore

__all__ = ["DubOrder", "start_dub"]


@dataclass(frozen=True, slots=True)
class DubOrder:
    """Everything a dub is asked for."""

    source: Path
    target_language: str
    source_language: str | None = None
    #: Off by default (ADR-020's amendment).
    separate: bool = False
    bed_level: float = 1.0
    #: None makes a subtitles-only dub.
    voice_profile_id: str | None = None
    watermark: bool = True
    watermark_disabled_reason: str | None = None
    #: ``"auto"`` to detect the speakers, or how many there are. 1 skips
    #: detection, which is M7's behaviour (M8).
    speakers: int | str = "auto"
    #: Voices handed to the speakers found, in order of first appearance,
    #: round-robin. The first is the dub's voice if ``voice_profile_id`` is
    #: unset. Empty: every speaker speaks in the dub's voice.
    voice_pool: tuple[str, ...] = ()


def start_dub(db: DbEngine, jobs: JobStore, order: DubOrder) -> tuple[str, str]:
    """Create the project and queue its job; return ``(dub_id, job_id)``.

    Raises ``FileNotFoundError`` for a missing source, ``LookupError`` for an
    unknown voice, and ``ValueError`` for an unmarked dub with no reason or a
    bed level outside the mix. All three are checked before anything is
    written, so a refused order leaves no project behind.
    """
    if not order.source.is_file():
        raise FileNotFoundError(f"source not found: {order.source}")
    if not order.watermark and not (order.watermark_disabled_reason or "").strip():
        raise ValueError("watermarking can only be disabled with a reason (spec §6.2)")
    if not 0.0 <= order.bed_level <= 1.0:
        raise ValueError(f"bed_level {order.bed_level} is outside 0..1")
    parse_speakers(order.speakers)

    voice = order.voice_profile_id or (
        order.voice_pool[0] if order.voice_pool else None
    )
    with session_scope(db) as session:
        for profile_id in {voice, *order.voice_pool} - {None}:
            if session.get(VoiceProfile, profile_id) is None:
                raise LookupError(f"no voice profile with id {profile_id}")
        project = Dub(
            source_path=str(order.source),
            source_label=order.source.name,
            source_language=order.source_language,
            target_language=order.target_language,
            separate=order.separate,
            bed_level=order.bed_level,
            voice_profile_id=voice,
            watermark=order.watermark,
            watermark_disabled_reason=order.watermark_disabled_reason,
            speakers_requested=str(order.speakers),
            voice_pool=json.dumps(list(order.voice_pool)) if order.voice_pool else None,
        )
        session.add(project)
        session.flush()
        dub_id = project.id

    job_id = jobs.create(
        KIND,
        {
            "dub_id": dub_id,
            "source_path": str(order.source),
            "target_language": order.target_language,
            "source_language": order.source_language,
            "separate": order.separate,
            "speakers": order.speakers,
            "bed_level": order.bed_level,
            "voice_profile_id": voice,
            "watermark": order.watermark,
            "watermark_disabled_reason": order.watermark_disabled_reason,
        },
        [StageSpec(name) for name in STAGE_NAMES],
    )
    return dub_id, job_id
