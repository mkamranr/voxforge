"""Synthesis, takes, and watermark detection."""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, WebSocket, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from voxforge_api.access import AccessClass, accept, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.synthesis import DetectionRead, SynthesizeRequest, TakeRead
from voxforge_core.audio import detect as detect_watermark
from voxforge_core.audio.wav import read_wav
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Take
from voxforge_core.synthesis import SynthesisRequest, WatermarkRequiredError

router = APIRouter(prefix="/v1", tags=["synthesis"])

#: Detection reads the whole file into memory, so an unbounded upload is a
#: denial-of-service on a loopback service that is about to grow a LAN mode.
MAX_DETECT_BYTES = 64 * 1024 * 1024


def _to_read(take: Take) -> TakeRead:
    return TakeRead(
        id=take.id,
        profile_id=take.profile_id,
        text=take.text,
        engine_id=take.engine_id,
        engine_voice_id=take.engine_voice_id,
        content_hash=take.params_hash,
        duration_seconds=take.duration_seconds,
        sample_rate=take.sample_rate,
        watermark_scheme=take.watermark_scheme,
        watermark_disabled_reason=take.watermark_disabled_reason,
        starred=take.starred,
        created_at=take.created_at,
    )


@router.post("/synthesize", response_model=TakeRead, summary="Synthesize speech")
@access(AccessClass.CONSUMPTION)
async def synthesize(payload: SynthesizeRequest, resources: ResourcesDep) -> TakeRead:
    """Render text to a watermarked take."""
    service = resources.require_synthesis()

    try:
        result = service.synthesize(
            SynthesisRequest(
                profile_id=payload.profile_id,
                text=payload.text,
                watermark=payload.watermark,
                watermark_disabled_reason=payload.watermark_disabled_reason,
            )
        )
    except WatermarkRequiredError as error:
        # 422 rather than 400: the request was well-formed and semantically
        # rejected, which is the distinction that tells a client whether
        # retrying with different data could work.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

    with session_scope(resources.db) as session:
        take = session.get(Take, result.take_id)
        if take is None:  # pragma: no cover - written in the same transaction
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "take vanished")
        return _to_read(take)


@router.websocket("/synthesize/stream")
@access(AccessClass.CONSUMPTION)
async def synthesize_stream(websocket: WebSocket) -> None:
    """Stream audio a sentence at a time.

    Each message carries one sentence's audio as base64 PCM. Base64 costs a
    third more bytes, and it is still the right call here: the alternative is
    interleaving binary and text frames and having the client correlate them,
    which is more code on both sides to save bandwidth on a loopback socket.

    The engine is synchronous, so synthesis runs in a worker thread; doing it
    inline would block the event loop and stall every other request for the
    duration.
    """
    import anyio

    from voxforge_api.dependencies import AppResources

    await accept(websocket)

    resources = getattr(websocket.app.state, "resources", None)
    if not isinstance(resources, AppResources) or resources.synthesis is None:
        await websocket.send_json(
            {"type": "error", "message": "no TTS engine is available"}
        )
        await websocket.close()
        return

    service = resources.synthesis

    try:
        payload = await websocket.receive_json()
        request = SynthesizeRequest.model_validate(payload)
    except Exception as error:  # any malformed payload closes the socket
        await websocket.send_json({"type": "error", "message": str(error)})
        await websocket.close()
        return

    def render() -> list[dict[str, object]]:
        chunks: list[dict[str, object]] = []
        for chunk in service.stream(
            SynthesisRequest(
                profile_id=request.profile_id,
                text=request.text,
                watermark=request.watermark,
                watermark_disabled_reason=request.watermark_disabled_reason,
            )
        ):
            pcm = (chunk.audio.samples * 32767).astype("<i2").tobytes()
            chunks.append(
                {
                    "type": "chunk",
                    "index": chunk.index,
                    "total": chunk.total,
                    "text": chunk.text,
                    "sample_rate": chunk.audio.sample_rate,
                    "elapsed_seconds": round(chunk.elapsed_seconds, 4),
                    "pcm_base64": base64.b64encode(pcm).decode("ascii"),
                }
            )
        return chunks

    try:
        for message in await anyio.to_thread.run_sync(render):
            await websocket.send_json(message)
        await websocket.send_json({"type": "done"})
    except Exception as error:  # report and close, never hang
        await websocket.send_json({"type": "error", "message": str(error)})
    finally:
        await websocket.close()


@router.get("/takes", response_model=list[TakeRead], summary="List takes")
@access(AccessClass.CONSUMPTION)
async def list_takes(
    resources: ResourcesDep, profile_id: str | None = None, limit: int = 50
) -> list[TakeRead]:
    """Most recent takes first, optionally filtered to one profile."""
    statement = select(Take).order_by(Take.created_at.desc()).limit(min(limit, 200))
    if profile_id is not None:
        statement = statement.where(Take.profile_id == profile_id)

    with session_scope(resources.db) as session:
        return [_to_read(take) for take in session.scalars(statement)]


@router.get("/takes/{take_id}/audio", summary="Download a take's audio")
@access(AccessClass.CONSUMPTION)
async def take_audio(take_id: str, resources: ResourcesDep) -> FileResponse:
    """Stream a take's rendered audio."""
    with session_scope(resources.db) as session:
        take = session.get(Take, take_id)
        if take is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such take")
        path = Path(take.audio_path)

    if not path.is_file():
        # The row outlived its file. Reported distinctly from "no such take",
        # because the causes and the fixes are different.
        raise HTTPException(
            status.HTTP_410_GONE, "the audio for this take is no longer on disk"
        )
    return FileResponse(path, media_type="audio/wav", filename=f"{take_id}.wav")


@router.post("/takes/{take_id}/star", response_model=TakeRead, summary="Star a take")
@access(AccessClass.CONSUMPTION)
async def star_take(
    take_id: str, resources: ResourcesDep, starred: bool = True
) -> TakeRead:
    """Mark or unmark a take as a keeper."""
    with session_scope(resources.db) as session:
        take = session.get(Take, take_id)
        if take is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such take")
        take.starred = starred
        session.flush()
        return _to_read(take)


@router.post("/detect", response_model=DetectionRead, summary="Check for a watermark")
@access(AccessClass.CONSUMPTION)
async def detect_endpoint(file: UploadFile) -> DetectionRead:
    """Spec §6.3: users can drop any file in and check whether VoxForge made it."""
    import tempfile

    contents = await file.read(MAX_DETECT_BYTES + 1)
    if len(contents) > MAX_DETECT_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"file exceeds {MAX_DETECT_BYTES // (1024 * 1024)} MB",
        )

    with tempfile.TemporaryDirectory(prefix="voxforge-detect-") as scratch:
        path = Path(scratch) / "upload.wav"
        path.write_bytes(contents)
        try:
            buffer = read_wav(path)
        except Exception as error:  # any decode failure is bad user input
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                f"could not read this as 16-bit WAV audio: {error}",
            ) from error

    result = detect_watermark(buffer)
    return DetectionRead(
        detected=result.detected,
        confidence=round(result.confidence, 5),
        threshold=result.threshold,
        scheme=result.scheme,
        frames_analysed=result.frames_analysed,
        inconclusive=result.inconclusive,
    )
