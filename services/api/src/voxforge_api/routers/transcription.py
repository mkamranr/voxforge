"""Transcription, transcripts, and cleanup configuration."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.transcription import (
    TranscribeRequest,
    TranscriptRead,
)
from voxforge_core.asr.subtitles import to_srt, to_vtt
from voxforge_core.asr.transcription import TranscriptionRequest, looks_hallucinated
from voxforge_core.cleanup.rules import apply_rules
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Transcript

router = APIRouter(prefix="/v1", tags=["transcription"])


def _segments(transcript: Transcript) -> list[dict[str, object]]:
    try:
        loaded = json.loads(transcript.segments_json or "[]")
    except json.JSONDecodeError:
        return []
    return [item for item in loaded if isinstance(item, dict)]


def _to_read(transcript: Transcript) -> TranscriptRead:
    segments = _segments(transcript)
    return TranscriptRead(
        id=transcript.id,
        source_label=transcript.source_label,
        engine_id=transcript.engine_id,
        model_key=transcript.model_key,
        language=transcript.language,
        language_probability=transcript.language_probability,
        duration_seconds=transcript.duration_seconds,
        text=transcript.text,
        cleaned_text=transcript.cleaned_text,
        cleanup_applied=transcript.cleanup_applied,
        segment_count=len(segments),
        suspect_segments=[
            position
            for position, segment in enumerate(segments)
            if looks_hallucinated(segment)
        ],
        created_at=transcript.created_at,
    )


@router.post("/transcribe", response_model=TranscriptRead, summary="Transcribe audio")
@access(AccessClass.ADMINISTRATION)
async def transcribe(
    payload: TranscribeRequest, resources: ResourcesDep
) -> TranscriptRead:
    """Transcribe a file and store the result."""
    service = resources.require_transcription()
    audio = Path(payload.audio_path)

    try:
        result = service.transcribe(
            TranscriptionRequest(
                audio_path=audio,
                model_key=payload.model_key,
                language=payload.language,
                word_timestamps=payload.word_timestamps,
                vad=payload.vad,
            )
        )
    except FileNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

    if result.transcript_id is None:
        # Silence in, nothing out. Not an error -- a recording with no speech
        # has been transcribed correctly, and the answer is that it is empty.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "no speech was found in this audio",
        )

    if payload.cleanup:
        _apply_rules_cleanup(resources, result.transcript_id)

    with session_scope(resources.db) as session:
        stored = session.get(Transcript, result.transcript_id)
        if stored is None:  # pragma: no cover - written in the same call
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, "transcript lost"
            )
        return _to_read(stored)


def _apply_rules_cleanup(resources: ResourcesDep, transcript_id: str) -> None:
    """Run the rules pass and store the result alongside the original.

    Only the rules pass. The endpoint pass is a separate, explicit call: it can
    send text off the machine, and doing that as a side effect of transcription
    would be exactly the kind of implicit behaviour ADR-014 argues against.
    """
    settings = resources.cleanup_rules()
    with session_scope(resources.db) as session:
        stored = session.get(Transcript, transcript_id)
        if stored is None:
            return
        result = apply_rules(stored.text, settings)
        if result.changed:
            stored.cleaned_text = result.text
            stored.cleanup_applied = "rules"


@router.get(
    "/transcripts", response_model=list[TranscriptRead], summary="List transcripts"
)
@access(AccessClass.CONSUMPTION)
async def list_transcripts(
    resources: ResourcesDep, limit: int = 50
) -> list[TranscriptRead]:
    """Most recent transcripts first."""
    with session_scope(resources.db) as session:
        return [
            _to_read(row)
            for row in session.scalars(
                select(Transcript)
                .order_by(Transcript.created_at.desc())
                .limit(min(limit, 200))
            )
        ]


@router.get(
    "/transcripts/{transcript_id}", response_model=TranscriptRead, summary="Get one"
)
@access(AccessClass.CONSUMPTION)
async def get_transcript(transcript_id: str, resources: ResourcesDep) -> TranscriptRead:
    """One transcript by id."""
    with session_scope(resources.db) as session:
        stored = session.get(Transcript, transcript_id)
        if stored is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such transcript")
        return _to_read(stored)


@router.get("/transcripts/{transcript_id}/export", summary="Export a transcript")
@access(AccessClass.CONSUMPTION)
async def export_transcript(
    transcript_id: str, resources: ResourcesDep, format: str = "txt"
) -> Response:
    """Export as txt, json, srt, or vtt.

    SRT and VTT here are *valid*, not *compliant*: spec §3's line-length and
    reading-rate rules are M6's subtitle segmentation work. The response says
    so in a header rather than letting a caller assume otherwise.
    """
    with session_scope(resources.db) as session:
        stored = session.get(Transcript, transcript_id)
        if stored is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such transcript")
        segments = _segments(stored)
        text = stored.cleaned_text or stored.text
        label = stored.source_label

    extension = format.lower()
    content: str
    media_type: str

    if extension == "txt":
        content, media_type = text, "text/plain"
    elif extension == "json":
        content = json.dumps(
            {"text": text, "segments": segments}, indent=2, ensure_ascii=False
        )
        media_type = "application/json"
    elif extension == "srt":
        content, media_type = to_srt(segments), "application/x-subrip"
    elif extension == "vtt":
        content, media_type = to_vtt(segments), "text/vtt"
    else:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"unknown format {format!r}; expected one of ['json', 'srt', 'txt', 'vtt']",
        )

    headers = {
        "Content-Disposition": f'attachment; filename="{Path(label).stem}.{extension}"'
    }
    if extension in {"srt", "vtt"}:
        # Stated in the response, not just the docs. A caller that treats this
        # as a compliant subtitle file will find out from here rather than
        # from a rejected delivery.
        headers["X-VoxForge-Subtitle-Compliance"] = "not-enforced-until-m5"

    return Response(content=content, media_type=media_type, headers=headers)
