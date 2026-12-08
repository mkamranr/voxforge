"""Live dictation over a WebSocket.

Split from the transcription router when it crossed spec rule 4's 400-line
limit. The split is along a real seam: everything here is one long-lived
connection with its own state machine, and everything there is a request and a
response.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from fastapi import APIRouter, WebSocket

from voxforge_api.access import AccessClass, accept, access

router = APIRouter(prefix="/v1", tags=["dictation"])


@router.websocket("/dictate")
@access(AccessClass.CONSUMPTION)
async def dictate(websocket: WebSocket) -> None:
    """Live dictation: PCM in, stabilising text out.

    The client sends 16-bit little-endian mono PCM as binary frames at the
    sample rate it announced, and a ``{"type": "stop"}`` text frame to finish.
    The server replies with ``partial`` messages carrying committed and
    tentative text, then a single ``final``.

    Committed text will not change; tentative text may be revised or withdrawn.
    A client that renders them identically will appear to rewrite itself, which
    is the thing the local-agreement design exists to avoid -- so the
    distinction is in the protocol rather than left to convention.

    Transcription is synchronous and runs in a worker thread. Inline it would
    block the event loop for the duration of every pass, stalling the rest of
    the application while someone dictates.
    """
    import json as jsonlib
    import tempfile

    import anyio

    from voxforge_api.dependencies import AppResources
    from voxforge_core.asr.dictation import DictationSession, pcm16_to_float32
    from voxforge_core.asr.transcription import TranscriptionRequest
    from voxforge_core.audio.wav import AudioBuffer, write_wav

    await accept(websocket)

    resources = getattr(websocket.app.state, "resources", None)
    if not isinstance(resources, AppResources) or resources.transcription is None:
        await websocket.send_json(
            {"type": "error", "message": "no speech-recognition engine is available"}
        )
        await websocket.close()
        return

    service = resources.transcription
    scratch_root = resources.settings.scratch_dir

    try:
        opening = await websocket.receive_json()
    except Exception as error:  # a malformed opening closes the socket
        await websocket.send_json({"type": "error", "message": str(error)})
        await websocket.close()
        return

    sample_rate = int(opening.get("sample_rate", 16000))
    model_key = str(opening.get("model") or "base")
    language = opening.get("language") or None
    session = DictationSession(sample_rate=sample_rate)

    def transcribe_buffer(buffer: AudioBuffer | None) -> str:
        """Transcribe an AudioBuffer via a scratch file.

        A file rather than an in-memory handoff, because the engine lives in
        another process and ADR-011 keeps audio off the JSON pipe. It is
        transient: dictation audio is never retained (ADR-013), and persist is
        off so nothing reaches the database either.
        """
        if buffer is None or buffer.frames == 0:
            return ""

        # On the data volume, not in /tmp: the engine may be in another
        # container (ADR-018). See ``Settings.scratch_dir``.
        scratch_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="voxforge-dictate-", dir=scratch_root
        ) as scratch:
            path = Path(scratch) / "audio.wav"
            write_wav(path, buffer)
            result = service.transcribe(
                TranscriptionRequest(
                    audio_path=path,
                    model_key=model_key,
                    language=language,
                    word_timestamps=False,
                    persist=False,
                )
            )
        return result.text

    def transcribe_window() -> str:
        """One pass over the current sliding window."""
        return transcribe_buffer(session.window())

    def transcribe_full() -> str:
        """One pass over the whole recording, for the final transcript."""
        return transcribe_buffer(session.full_recording())

    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                break

            text_frame = message.get("text")
            if text_frame is not None:
                try:
                    command = jsonlib.loads(text_frame)
                except jsonlib.JSONDecodeError:
                    continue
                if command.get("type") == "stop":
                    break
                continue

            payload = message.get("bytes")
            if payload:
                session.add_audio(pcm16_to_float32(payload))

            if session.should_transcribe():
                hypothesis = await anyio.to_thread.run_sync(transcribe_window)
                update = session.accept(hypothesis)
                await websocket.send_json(
                    {
                        "type": "partial",
                        "committed": update.committed,
                        "tentative": update.tentative,
                        "recorded_seconds": round(session.recorded_seconds, 2),
                    }
                )

        # The final transcript comes from one pass over the *whole* recording,
        # not from the last window. Stitching a window onto committed text
        # duplicates the overlap once the window has slid past the start --
        # observed in real output as "speech synthesis and speech Each
        # synthesis and speech recognition". A single pass has no seam.
        if session.has_full_recording:
            final_text = session.final_from_full(
                await anyio.to_thread.run_sync(transcribe_full)
            )
        else:
            # Recording too long to retain in full; stitch, and accept the
            # seams rather than losing the transcript.
            hypothesis = await anyio.to_thread.run_sync(transcribe_window)
            session.accept(hypothesis)
            final_text = session.finish()

        await websocket.send_json(
            {
                "type": "final",
                "text": final_text,
                "recorded_seconds": round(session.recorded_seconds, 2),
            }
        )
    except Exception as error:  # report and close, never hang
        with suppress(Exception):
            await websocket.send_json({"type": "error", "message": str(error)})
    finally:
        with suppress(Exception):
            await websocket.close()
