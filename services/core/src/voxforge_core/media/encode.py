"""Speech in the formats OpenAI's speech API returns (ADR-027).

``wav`` and ``pcm`` need no encoder. ``mp3``, ``opus`` (in Ogg), ``aac``
(ADTS) and ``flac`` are one ffmpeg process each, through the pinned build
(ADR-021), which carries libmp3lame, libopus, aac and flac. Argument vectors,
never a shell string.

Streaming feeds 16-bit PCM to ffmpeg's stdin as sentences arrive and yields
its stdout as it comes, so the first bytes leave before the last sentence is
spoken.
"""

from __future__ import annotations

import io
import os
import subprocess
import threading
import wave
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np

from voxforge_core.audio.wav import AudioBuffer
from voxforge_core.media.ffmpeg import FfmpegTools

__all__ = [
    "FORMATS",
    "SpeechFormat",
    "encode_file",
    "pcm16",
    "stream_encoded",
]


@dataclass(frozen=True, slots=True)
class SpeechFormat:
    """One response format: its media type and, if encoded, ffmpeg's output."""

    media_type: str
    codec: tuple[str, ...] = ()

    @property
    def needs_ffmpeg(self) -> bool:
        """Whether ffmpeg produces this format."""
        return bool(self.codec)


FORMATS: Final[dict[str, SpeechFormat]] = {
    "wav": SpeechFormat("audio/wav"),
    "pcm": SpeechFormat("audio/pcm"),
    "mp3": SpeechFormat(
        "audio/mpeg", ("-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3")
    ),
    "opus": SpeechFormat("audio/ogg", ("-c:a", "libopus", "-b:a", "64k", "-f", "ogg")),
    "aac": SpeechFormat("audio/aac", ("-c:a", "aac", "-b:a", "128k", "-f", "adts")),
    "flac": SpeechFormat("audio/flac", ("-c:a", "flac", "-f", "flac")),
}


def pcm16(buffer: AudioBuffer) -> bytes:
    """Little-endian signed 16-bit samples, clipped as ``write_wav`` clips."""
    clipped = np.clip(buffer.samples, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def _input_args(tools: FfmpegTools, sample_rate: int) -> list[str]:
    return [
        str(tools.ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
    ]


def encode_file(tools: FfmpegTools | None, source: Path, name: str) -> bytes:
    """A finished WAV take as ``name``'s bytes."""
    target = FORMATS[name]
    if name == "wav":
        return source.read_bytes()
    with wave.open(str(source), "rb") as handle:
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    if name == "pcm":
        return frames
    if tools is None:
        raise RuntimeError(f"{name} needs ffmpeg, and none is configured")
    result = subprocess.run(  # noqa: S603 - argv vector, no shell
        [*_input_args(tools, rate), *target.codec, "pipe:1"],
        input=frames,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg could not encode {name}: {result.stderr.decode(errors='replace')}"
        )
    return result.stdout


def _wav_header(sample_rate: int) -> bytes:
    """A header for a stream of unknown length: sizes at their maximum."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"")
    header = bytearray(buffer.getvalue())
    header[4:8] = (0xFFFFFFFF).to_bytes(4, "little")
    header[40:44] = (0xFFFFFFFF).to_bytes(4, "little")
    return bytes(header)


def stream_encoded(
    tools: FfmpegTools | None,
    chunks: Iterable[AudioBuffer],
    name: str,
    sample_rate: int,
) -> Iterator[bytes]:
    """Encode audio as it is produced, yielding bytes as they are ready."""
    target = FORMATS[name]
    if not target.needs_ffmpeg:
        if name == "wav":
            yield _wav_header(sample_rate)
        for chunk in chunks:
            yield pcm16(chunk)
        return
    if tools is None:
        raise RuntimeError(f"{name} needs ffmpeg, and none is configured")

    process = subprocess.Popen(  # noqa: S603 - argv vector, no shell
        [*_input_args(tools, sample_rate), *target.codec, "pipe:1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    stdin, stdout = process.stdin, process.stdout
    if stdin is None or stdout is None:  # pragma: no cover - both are PIPE
        raise RuntimeError("ffmpeg started without pipes")
    failure: list[BaseException] = []

    def feed() -> None:
        try:
            for chunk in chunks:
                stdin.write(pcm16(chunk))
                stdin.flush()
        except BaseException as error:  # surfaced to the reader below
            failure.append(error)
        finally:
            stdin.close()

    feeder = threading.Thread(target=feed, name="speech-encoder", daemon=True)
    feeder.start()
    try:
        while block := os.read(stdout.fileno(), 16384):
            yield block
    finally:
        feeder.join(timeout=5)
        if process.poll() is None:
            process.kill()
        process.wait()
        stdout.close()
    if failure:
        raise failure[0]
