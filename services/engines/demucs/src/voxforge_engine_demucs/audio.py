"""WAV in and out, with the standard library and NumPy.

The api container's ffmpeg writes the input as 16-bit PCM at the model's rate,
so this side reads exactly that and nothing else. torchaudio's loaders would
work too, but they pull in a backend question this engine has no reason to
answer.
"""

from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np
import numpy.typing as npt

__all__ = ["Audio", "read_wav", "write_wav"]

Audio = npt.NDArray[np.float32]

_INT16_SCALE = 32768.0


def read_wav(path: Path) -> tuple[Audio, int]:
    """``(samples, rate)`` with samples shaped ``(channels, frames)`` in [-1, 1)."""
    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2:
            raise ValueError(
                f"{path.name} is {8 * reader.getsampwidth()}-bit; expected 16-bit PCM"
            )
        channels = reader.getnchannels()
        rate = reader.getframerate()
        raw = reader.readframes(reader.getnframes())

    interleaved = np.frombuffer(raw, dtype="<i2").astype(np.float32) / _INT16_SCALE
    return interleaved.reshape(-1, channels).T.copy(), rate


def write_wav(path: Path, samples: Audio, rate: int) -> None:
    """Write ``(channels, frames)`` samples as 16-bit PCM, atomically.

    Clipped rather than wrapped: a separated stem can overshoot full scale by a
    little, and wrapping turns that into a click at full volume.
    """
    clipped = np.clip(samples, -1.0, 1.0 - 1.0 / _INT16_SCALE)
    pcm = (clipped.T * _INT16_SCALE).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with wave.open(str(partial), "wb") as writer:
            writer.setnchannels(samples.shape[0])
            writer.setsampwidth(2)
            writer.setframerate(rate)
            writer.writeframes(pcm.tobytes())
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
