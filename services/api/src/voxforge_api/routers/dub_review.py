"""The review screen's other two needs: voices per speaker, and the preview.

The preview is the dub's voice track as the last re-dub left it (ADR-023),
served with Range support so the browser can seek a two-hour track without
downloading it. It is the voice alone: the review screen plays it against
the source video muted, which is what makes an edit hearable in seconds
rather than after a re-encode.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse, Response

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.dubs import SpeakerMerge, SpeakerVoice
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.dubbing.speaker_store import speaker_sample
from voxforge_core.jobs.kinds.dub.review import (
    merge_speaker,
    requeue,
    set_speaker_voice,
)

router = APIRouter(prefix="/v1/dubs", tags=["dubbing"])


@router.put(
    "/{dub_id}/speakers/{speaker}",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Choose the voice that speaks one speaker's lines",
)
@access(AccessClass.CONSUMPTION)
def put_speaker_voice(
    dub_id: str, speaker: str, payload: SpeakerVoice, resources: ResourcesDep
) -> dict[str, str | None]:
    """Set or clear a speaker's voice, and re-dub only that speaker's lines.

    Accepted rather than OK: the audio changes when the queued re-dub runs.
    """
    try:
        set_speaker_voice(resources.db, dub_id, speaker, payload.voice_profile_id)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    job_id = requeue(resources.db, resources.require_jobs(), dub_id)
    return {"speaker": speaker, "redub_job_id": job_id}


@router.post(
    "/{dub_id}/speakers/{speaker}/merge",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Relabel every line of one speaker as another",
)
@access(AccessClass.CONSUMPTION)
def post_speaker_merge(
    dub_id: str, speaker: str, payload: SpeakerMerge, resources: ResourcesDep
) -> dict[str, str | int | None]:
    """Merge ``speaker`` into ``payload.into``; re-dub lines whose voice changes.

    Diarization's commonest error is one person found as two (ADR-025). This
    fixes it in one request rather than one relabel per line.
    """
    try:
        moved = merge_speaker(resources.db, dub_id, speaker, payload.into)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    job_id = requeue(resources.db, resources.require_jobs(), dub_id)
    return {"speaker": payload.into, "lines_moved": moved, "redub_job_id": job_id}


@router.get(
    "/{dub_id}/speakers/{speaker}/sample",
    summary="A few seconds of one speaker, from the source",
)
@access(AccessClass.CONSUMPTION)
def get_speaker_sample(dub_id: str, speaker: str, resources: ResourcesDep) -> Response:
    """Their longest line from the original audio, so the editor knows who it is.

    The original, not the dub: the point is to recognise the person.
    """
    try:
        body = speaker_sample(resources.db, dub_id, speaker)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    return Response(body, media_type="audio/wav", headers={"Cache-Control": "no-cache"})


@router.get("/{dub_id}/preview", summary="The dub's voice track, as it is now")
@access(AccessClass.CONSUMPTION)
def preview(dub_id: str, resources: ResourcesDep) -> FileResponse:
    """The voice track, with its version in a header so a client can cache it."""
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")
        recorded, version = project.track_path, project.track_version
    if recorded is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "this dub has no voice track yet"
        )
    path = Path(recorded)
    # Only ever serve from the dubs folder, whatever the row says.
    root = (resources.settings.data_dir / "dubs").resolve()
    if not path.resolve().is_relative_to(root) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the voice track is gone")
    return FileResponse(
        path,
        media_type="audio/wav",
        headers={"X-Track-Version": str(version), "Cache-Control": "no-cache"},
    )
