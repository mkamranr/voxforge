"""OpenAI-compatible ``/v1/audio/{speech,transcriptions,voices}`` (ADR-027).

A translation layer over the synthesis and transcription services, which do
not change. Every refusal uses OpenAI's error shape and names its parameter.
Speech is watermarked and stored as a take, streamed or not; there is no
parameter to turn the watermark off (spec section 6.2).
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from typing import Final

import anyio
import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import FormData, UploadFile

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import AppResources, ResourcesDep
from voxforge_api.openai_compat.errors import OpenAIError, invalid
from voxforge_api.openai_compat.speech import (
    check_asr_model,
    check_tts_model,
    delivery_for,
    list_profiles,
    resolve_voice,
)
from voxforge_api.openai_compat.transcripts import (
    GRANULARITIES,
    TRANSCRIPT_FORMATS,
    render,
)
from voxforge_core.asr.transcription import TranscriptionRequest
from voxforge_core.audio.wav import AudioBuffer
from voxforge_core.media.encode import FORMATS, encode_file, stream_encoded
from voxforge_core.media.ffmpeg import FfmpegTools
from voxforge_core.media.tools import FfmpegUnavailable, locate_tools
from voxforge_core.synthesis import (
    StreamChunk,
    SynthesisRequest,
    SynthesisService,
)

router = APIRouter(prefix="/v1/audio", tags=["openai-compatible"])

#: OpenAI's own limit on ``input``.
MAX_INPUT_CHARACTERS: Final = 4096
#: Uploads for transcription. OpenAI's is 25 MB; a local engine can take more.
MAX_TRANSCRIPTION_BYTES: Final = 512 * 1024 * 1024
TAKE_HEADER: Final = "X-VoxForge-Take-Id"
_TRANSCRIPTION_FIELDS: Final = frozenset(
    {
        "file",
        "model",
        "language",
        "prompt",
        "response_format",
        "temperature",
        "timestamp_granularities[]",
    }
)


class VoiceId(BaseModel):
    """The object form of ``voice``, ``{"id": ...}``, newer SDKs send."""

    model_config = ConfigDict(extra="forbid")
    id: str


class SpeechRequest(BaseModel):
    """The body of ``POST /v1/audio/speech``. Anything else is refused."""

    model_config = ConfigDict(extra="forbid")

    model: str
    input: str = Field(min_length=1, max_length=MAX_INPUT_CHARACTERS)
    voice: str | VoiceId
    response_format: str = "mp3"
    speed: float = 1.0
    instructions: str | None = Field(default=None, max_length=MAX_INPUT_CHARACTERS)
    stream_format: str | None = None


def _service(resources: AppResources) -> SynthesisService:
    try:
        return resources.require_synthesis()
    except HTTPException as error:
        raise OpenAIError(
            str(error.detail), status_code=503, code="engine_unavailable"
        ) from error


def _tools(resources: AppResources, response_format: str) -> FfmpegTools | None:
    if not FORMATS[response_format].needs_ffmpeg:
        return None
    try:
        return locate_tools(resources.settings.ffmpeg_dir)
    except FfmpegUnavailable as error:
        raise OpenAIError(
            f"{response_format} needs ffmpeg, which is not available: {error}. "
            "wav and pcm need nothing.",
            status_code=503,
            param="response_format",
            code="encoder_unavailable",
        ) from error


def _not_installed(error: LookupError) -> OpenAIError:
    return invalid("voice", str(error), code="voice_not_installed")


@router.post("/speech", summary="Speech, as OpenAI's API makes it")
@access(AccessClass.CONSUMPTION)
async def speech(payload: SpeechRequest, resources: ResourcesDep) -> Response:
    """Render ``input`` in ``voice`` and return it as ``response_format``."""
    check_tts_model(payload.model)
    if payload.response_format not in FORMATS:
        raise invalid(
            "response_format",
            f"response_format must be one of {', '.join(FORMATS)}",
        )
    if payload.stream_format not in (None, "audio"):
        raise invalid(
            "stream_format", "stream_format 'audio' is supported; 'sse' is not"
        )
    voice = payload.voice.id if isinstance(payload.voice, VoiceId) else payload.voice
    choice = resolve_voice(resources.db, voice, resources.settings.voice_aliases)
    delivery = delivery_for(
        choice, speed=payload.speed, instructions=payload.instructions
    )
    service = _service(resources)
    tools = _tools(resources, payload.response_format)
    request = SynthesisRequest(
        profile_id=choice.profile_id, text=payload.input, delivery=delivery
    )
    media_type = FORMATS[payload.response_format].media_type

    if payload.stream_format == "audio":
        return await _streamed(service, tools, request, payload.response_format)

    def render_take() -> tuple[str, bytes]:
        take = service.synthesize(request)
        return take.take_id, encode_file(
            tools, take.audio_path, payload.response_format
        )

    try:
        take_id, body = await anyio.to_thread.run_sync(render_take)
    except LookupError as error:
        raise _not_installed(error) from error
    return Response(body, media_type=media_type, headers={TAKE_HEADER: take_id})


async def _streamed(
    service: SynthesisService,
    tools: FfmpegTools | None,
    request: SynthesisRequest,
    response_format: str,
) -> Response:
    """Encoded bytes as sentences finish, and the whole stored as a take.

    The first sentence is rendered before the response starts, so a request
    that cannot succeed is still refused with a status code rather than a
    stream that stops.
    """
    try:
        plan = await anyio.to_thread.run_sync(service.prepare, request)
    except LookupError as error:
        raise _not_installed(error) from error
    chunks = service.stream(request)
    first: StreamChunk | None = await anyio.to_thread.run_sync(next, chunks, None)
    if first is None:
        raise invalid("input", "input has no words to speak", code="invalid_value")

    spoken: list[AudioBuffer] = []

    def audio() -> Iterator[AudioBuffer]:
        for chunk in chain([first], chunks):
            spoken.append(chunk.raw or chunk.audio)
            yield chunk.audio

    def body() -> Iterator[bytes]:
        yield from stream_encoded(
            tools, audio(), response_format, first.audio.sample_rate
        )
        whole = AudioBuffer(
            np.concatenate([piece.samples for piece in spoken]),
            first.audio.sample_rate,
        )
        # Unmarked sentences, marked once as a whole by ``store``.
        service.store(plan, whole, request.text)

    return StreamingResponse(body(), media_type=FORMATS[response_format].media_type)


async def _spool(upload: UploadFile, directory: Path) -> Path:
    suffix = Path(upload.filename or "audio").suffix[:16] or ".bin"
    target = directory / f"upload{suffix}"
    written = 0
    with target.open("wb") as handle:
        while block := await upload.read(1024 * 1024):
            written += len(block)
            if written > MAX_TRANSCRIPTION_BYTES:
                raise OpenAIError(
                    f"file is larger than {MAX_TRANSCRIPTION_BYTES} bytes",
                    status_code=413,
                    param="file",
                    code="file_too_large",
                )
            handle.write(block)
    return target


@router.post("/transcriptions", summary="Transcription, as OpenAI's API does it")
@access(AccessClass.CONSUMPTION)
async def transcriptions(request: Request, resources: ResourcesDep) -> Response:
    """Transcribe an uploaded file into ``response_format``."""
    # As a context manager, so the spooled upload is closed whatever happens.
    async with request.form(max_part_size=MAX_TRANSCRIPTION_BYTES) as form:
        return await _transcribe(form, resources)


async def _transcribe(form: FormData, resources: AppResources) -> Response:
    for key in form:
        if key not in _TRANSCRIPTION_FIELDS:
            raise invalid(
                key,
                f"Unrecognized request argument supplied: {key}",
                "unknown_parameter",
            )
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        raise invalid("file", "file is required", "missing_required_parameter")
    model = form.get("model")
    if not isinstance(model, str):
        raise invalid("model", "model is required", "missing_required_parameter")
    check_asr_model(model)

    response_format = str(form.get("response_format") or "json")
    if response_format not in TRANSCRIPT_FORMATS:
        raise invalid(
            "response_format",
            f"response_format must be one of {', '.join(TRANSCRIPT_FORMATS)}",
        )
    granularities = {str(value) for value in form.getlist("timestamp_granularities[]")}
    if granularities - GRANULARITIES:
        raise invalid(
            "timestamp_granularities[]", "timestamp granularities are segment and word"
        )
    if granularities and response_format != "verbose_json":
        raise invalid(
            "timestamp_granularities[]",
            "timestamp_granularities needs response_format verbose_json",
        )
    if str(form.get("prompt") or "").strip():
        raise invalid("prompt", "the Tier-0 engine does not take a prompt")
    temperature = str(form.get("temperature") or "0")
    try:
        if float(temperature) != 0.0:
            raise ValueError(temperature)
    except ValueError as error:
        raise invalid("temperature", "only temperature 0 is supported") from error
    language = str(form.get("language") or "").strip() or None

    try:
        service = resources.require_transcription()
    except HTTPException as error:
        raise OpenAIError(
            str(error.detail), status_code=503, code="engine_unavailable"
        ) from error

    scratch_root = resources.settings.scratch_dir
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="voxforge-openai-", dir=scratch_root
    ) as scratch:
        path = await _spool(upload, Path(scratch))
        job = TranscriptionRequest(
            audio_path=path,
            language=language,
            word_timestamps="word" in granularities,
            label=upload.filename or "openai-upload",
        )
        try:
            result = await anyio.to_thread.run_sync(service.transcribe, job)
        except LookupError as error:
            raise invalid("model", str(error), "model_not_installed") from error
    return render(result, response_format, granularities)


@router.get("/voices", summary="The voices speech may use")
@access(AccessClass.CONSUMPTION)
async def voices(resources: ResourcesDep) -> JSONResponse:
    """Every profile, in the list shape OpenAI's model list uses."""
    aliases = resources.settings.voice_aliases
    data = [
        {
            "id": profile.id,
            "object": "voice",
            "name": profile.name,
            "engine": profile.engine_id,
            "consent_class": profile.consent_class.value,
            "aliases": sorted(
                alias
                for alias, target in aliases.items()
                if target in (profile.id, profile.name)
            ),
        }
        for profile in list_profiles(resources.db)
    ]
    return JSONResponse({"object": "list", "data": data})
