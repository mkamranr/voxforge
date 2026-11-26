"""Dubbing projects, their segments, and subtitle export.

The editing route is the one with a design in it. Segments are regenerated
every time the pipeline runs, so a human edit has to survive a re-run -- which
is what ``edited`` is for. Everything else here is reading.

Creating a project deliberately does *not* probe the file. Stage 1 of the job
does that, with the binary it already needs, and duplicating it here would mean
the backend holding an ffmpeg handle to answer a question the worker is about
to ask properly. The route checks only that the path exists, which is the
refusal worth making before a job is queued at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from voxforge_api.dependencies import ResourcesDep
from voxforge_api.routers.jobs import STAGE_NAMES
from voxforge_api.schemas.dubs import (
    DubCreate,
    DubCreated,
    DubRead,
    DubSummary,
    SegmentEdit,
    SegmentRead,
    ViolationRead,
)
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.export import to_dual_srt, to_srt, to_vtt
from voxforge_core.dubbing.subtitles import (
    SubtitleRules,
    TimedText,
    lint,
    wrap_lines,
)
from voxforge_core.jobs.kinds import dub as dub_kind
from voxforge_core.jobs.records import StageSpec

router = APIRouter(prefix="/v1/dubs", tags=["dubs"])


def _final_text(segment: DubSegment) -> str:
    """What would be synthesized for this line.

    Adapted, else literal, else the source. Resolved server-side so a client
    cannot disagree about which version is the live one.
    """
    return segment.adapted_text or segment.literal_text or segment.source_text


#: One shared rule set. Per-project rules are an M7 concern -- children's
#: content uses a lower reading rate -- and inventing the setting now would
#: mean guessing where it lives.
_RULES = SubtitleRules()


def _segment_read(segment: DubSegment) -> SegmentRead:
    text = _final_text(segment)
    lines = wrap_lines(text, _RULES)
    displayed = TimedText("\n".join(lines), segment.start_seconds, segment.end_seconds)
    return SegmentRead(
        index=segment.index,
        start_seconds=segment.start_seconds,
        end_seconds=segment.end_seconds,
        source_text=segment.source_text,
        literal_text=segment.literal_text,
        critique=segment.critique,
        adapted_text=segment.adapted_text,
        speaker=segment.speaker,
        edited=segment.edited,
        text=text,
        lines=lines,
        violations=[
            ViolationRead(code=str(v.code), detail=v.detail)
            for v in lint(displayed, _RULES)
        ],
    )


def _summary(project: Dub, segment_count: int) -> DubSummary:
    return DubSummary(
        id=project.id,
        source_label=project.source_label,
        source_language=project.source_language,
        target_language=project.target_language,
        duration_seconds=project.duration_seconds,
        separate=project.separate,
        bed_level=project.bed_level,
        voice_profile_id=project.voice_profile_id,
        output_path=project.output_path,
        created_at=project.created_at,
        segment_count=segment_count,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_dub(payload: DubCreate, resources: ResourcesDep) -> DubCreated:
    """Create a project and queue the job that fills it."""
    source = Path(payload.source_path)
    if not source.is_file():
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"source not found: {payload.source_path}"
        )

    with session_scope(resources.db) as session:
        # Checked here as well as at stage 1, because here it is a 404 on the
        # request that named it rather than a failed job to go and find.
        if payload.voice_profile_id is not None and (
            session.get(VoiceProfile, payload.voice_profile_id) is None
        ):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"no voice profile with id {payload.voice_profile_id}",
            )
        project = Dub(
            source_path=str(source),
            source_label=source.name,
            source_language=payload.source_language,
            target_language=payload.target_language,
            separate=payload.separate,
            bed_level=payload.bed_level,
            voice_profile_id=payload.voice_profile_id,
        )
        session.add(project)
        session.flush()
        dub_id = project.id

    job_id = resources.require_jobs().create(
        dub_kind.KIND,
        {
            "dub_id": dub_id,
            "source_path": str(source),
            "target_language": payload.target_language,
            "source_language": payload.source_language,
            "separate": payload.separate,
            "bed_level": payload.bed_level,
            "voice_profile_id": payload.voice_profile_id,
            "watermark": payload.watermark,
            "watermark_disabled_reason": payload.watermark_disabled_reason,
        },
        # The jobs router's table, not a second copy of it:
        # test_job_stage_names.py holds that one to the real definition,
        # and a private duplicate here would sit outside that guard.
        [StageSpec(name) for name in STAGE_NAMES[dub_kind.KIND]],
    )

    return DubCreated(id=dub_id, job_id=job_id, target_language=payload.target_language)


@router.get("")
def list_dubs(resources: ResourcesDep) -> list[DubSummary]:
    """Every project, newest first."""
    with session_scope(resources.db) as session:
        projects = list(session.scalars(select(Dub).order_by(Dub.created_at.desc())))
        return [_summary(project, len(project.segments)) for project in projects]


@router.get("/{dub_id}")
def read_dub(dub_id: str, resources: ResourcesDep) -> DubRead:
    """One project with its segments in order."""
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")
        summary = _summary(project, len(project.segments))
        return DubRead(
            **summary.model_dump(),
            segments=[_segment_read(segment) for segment in project.segments],
        )


@router.patch("/{dub_id}/segments/{index}")
def edit_segment(
    dub_id: str, index: int, payload: SegmentEdit, resources: ResourcesDep
) -> SegmentRead:
    """Replace one segment's adapted text.

    Sets ``edited``, which is what stops a later re-run from regenerating over
    a human's wording.
    """
    with session_scope(resources.db) as session:
        if session.get(Dub, dub_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")

        segment = session.scalar(
            select(DubSegment).where(
                DubSegment.dub_id == dub_id, DubSegment.index == index
            )
        )
        if segment is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such segment")

        segment.adapted_text = payload.adapted_text
        segment.edited = True
        session.flush()
        return _segment_read(segment)


@router.get("/{dub_id}/subtitles")
def export_subtitles(
    dub_id: str,
    resources: ResourcesDep,
    subtitle_format: Literal["srt", "vtt"] = Query("srt", alias="format"),
    dual: bool = False,
) -> Response:
    """Subtitles for a project, in the target language or both.

    Exports whatever exists. A dub halfway through its pipeline has no
    translation yet, and its source-language subtitles are still worth seeing --
    refusing until the whole pipeline finished would make the review UI useless
    for exactly the period a reviewer is watching it.
    """
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")

        target = [
            TimedText(_final_text(s), s.start_seconds, s.end_seconds)
            for s in project.segments
        ]
        source = [
            TimedText(s.source_text, s.start_seconds, s.end_seconds)
            for s in project.segments
        ]

    if dual:
        body = to_dual_srt(source, target)
        media_type = "application/x-subrip"
    elif subtitle_format == "vtt":
        body = to_vtt(target)
        media_type = "text/vtt"
    else:
        body = to_srt(target)
        media_type = "application/x-subrip"

    return Response(content=body, media_type=media_type)
