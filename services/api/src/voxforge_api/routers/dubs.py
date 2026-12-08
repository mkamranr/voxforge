"""Dubbing projects, their segments, and subtitle export.

The editing route is the one with a design in it. Segments are regenerated
every time the pipeline runs, so a human edit has to survive a re-run -- which
is what ``edited`` is for. Since M7 an edit also queues a re-dub of the
project (ADR-023), and the response names it, so the review screen can show
the line as re-dubbing until the track version moves.

Creating a project deliberately does *not* probe the file. Stage 1 of the job
does that, with the binary it already needs, and duplicating it here would mean
the backend holding an ffmpeg handle to answer a question the worker is about
to ask properly. The route checks only that the path exists, which is the
refusal worth making before a job is queued at all.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.dubs import (
    DirectionRead,
    DubCreate,
    DubCreated,
    DubRead,
    DubSummary,
    SegmentEdit,
    SegmentRead,
    SpeakerRead,
    ViolationRead,
)
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.dubbing.export import to_dual_srt, to_srt, to_vtt
from voxforge_core.dubbing.speaker_store import summarise_speakers
from voxforge_core.dubbing.subtitles import (
    SubtitleRules,
    TimedText,
    lint,
    wrap_lines,
)
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.kinds.dub.review import edit_line, redub_pending, requeue
from voxforge_core.translation.reviewer import reviewer_from_settings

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
        direction=segment.direction,
        direction_compiled=(
            DirectionRead.model_validate_json(segment.direction_json)
            if segment.direction_json
            else None
        ),
    )


def _speakers(project: Dub) -> list[SpeakerRead]:
    """In order of first appearance, then any with a voice and no lines."""
    voices = {row.speaker: row.voice_profile_id for row in project.speakers}
    return [
        SpeakerRead(
            speaker=found.speaker,
            voice_profile_id=found.voice_profile_id,
            line_count=found.lines,
            speech_seconds=found.speech_s,
            sample_start_seconds=found.sample_start_s,
            sample_end_seconds=found.sample_end_s,
        )
        for found in summarise_speakers(project.segments, voices)
    ]


def _speakers_found(project: Dub) -> int | None:
    """What diarization recorded, or None if it never ran or the record is junk."""
    if not project.diarization:
        return None
    try:
        found = json.loads(project.diarization).get("found")
    except (ValueError, AttributeError):
        return None
    return found if isinstance(found, int) else None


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
        track_version=project.track_version,
        export_stale=project.export_stale,
        speakers_requested=project.speakers_requested,
        speakers_found=_speakers_found(project),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
@access(AccessClass.ADMINISTRATION)
def create_dub(payload: DubCreate, resources: ResourcesDep) -> DubCreated:
    """Create a project and queue the job that fills it.

    The voice and the watermark are checked here as well as at stage 1,
    because here a bad order is a 404 or 422 on the request that made it
    rather than a failed job to go and find.
    """
    order = DubOrder(
        source=Path(payload.source_path),
        target_language=payload.target_language,
        source_language=payload.source_language,
        separate=payload.separate,
        bed_level=payload.bed_level,
        voice_profile_id=payload.voice_profile_id,
        watermark=payload.watermark,
        watermark_disabled_reason=payload.watermark_disabled_reason,
        speakers=payload.speakers,
        voice_pool=tuple(payload.voice_pool),
    )
    try:
        dub_id, job_id = start_dub(resources.db, resources.require_jobs(), order)
    except (FileNotFoundError, LookupError) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error

    return DubCreated(id=dub_id, job_id=job_id, target_language=payload.target_language)


@router.get("")
@access(AccessClass.CONSUMPTION)
def list_dubs(resources: ResourcesDep) -> list[DubSummary]:
    """Every project, newest first."""
    with session_scope(resources.db) as session:
        projects = list(session.scalars(select(Dub).order_by(Dub.created_at.desc())))
        return [_summary(project, len(project.segments)) for project in projects]


@router.get("/{dub_id}")
@access(AccessClass.CONSUMPTION)
def read_dub(dub_id: str, resources: ResourcesDep) -> DubRead:
    """One project with its segments in order."""
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")
        summary = _summary(project, len(project.segments))
        read = DubRead(
            **summary.model_dump(),
            segments=[_segment_read(segment) for segment in project.segments],
            speakers=_speakers(project),
        )
    if resources.jobs is not None:
        read.redub_pending = redub_pending(resources.jobs, dub_id)
    return read


@router.patch("/{dub_id}/segments/{index}")
@access(AccessClass.CONSUMPTION)
def edit_segment(
    dub_id: str, index: int, payload: SegmentEdit, resources: ResourcesDep
) -> SegmentRead:
    """Change one line's wording, direction or speaker, and re-dub it.

    Wording sets ``edited``, which stops a later re-run from regenerating
    over a human's words. A direction is compiled now, by the endpoint when
    one is configured and acknowledged, else by the offline rules (ADR-024).
    """
    reviewer = (
        reviewer_from_settings(resources.settings.data_dir)
        if payload.direction
        else None
    )
    try:
        edit_line(
            resources.db,
            dub_id,
            index,
            adapted_text=payload.adapted_text,
            direction=payload.direction,
            speaker=payload.speaker,
            chat=reviewer.chat if reviewer else None,
            cache_dir=resources.settings.data_dir / "cache" / "directions",
        )
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

    job_id = requeue(resources.db, resources.require_jobs(), dub_id)
    with session_scope(resources.db) as session:
        segment = session.scalar(
            select(DubSegment).where(
                DubSegment.dub_id == dub_id, DubSegment.index == index
            )
        )
        if segment is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such segment")
        read = _segment_read(segment)
    read.redub_job_id = job_id
    return read


@router.get("/{dub_id}/subtitles")
@access(AccessClass.CONSUMPTION)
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
