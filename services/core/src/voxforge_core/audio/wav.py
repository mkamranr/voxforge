"""Reading and writing 16-bit PCM WAV.

Deliberately narrow: the whole pipeline works in mono float32 at the engine's
sample rate, and everything else is converted at the edges. A format layer that
handles every case would be larger than the code that uses it, and this is the
only shape M2 produces.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

__all__ = ["AudioBuffer", "read_wav", "write_wav"]

#: The largest magnitude a signed 16-bit sample can hold.
_INT16_PEAK = 32767.0


@dataclass(frozen=True, slots=True)
class AudioBuffer:
    """Mono audio as float32 in [-1, 1], with its sample rate."""

    samples: NDArray[np.float32]
    sample_rate: int

    @property
    def duration_seconds(self) -> float:
        """Length in seconds."""
        return len(self.samples) / self.sample_rate if self.sample_rate else 0.0

    @property
    def frames(self) -> int:
        """Number of samples."""
        return len(self.samples)

    def peak(self) -> float:
        """Largest absolute sample. Zero for silence."""
        return float(np.max(np.abs(self.samples))) if self.samples.size else 0.0


def read_wav(path: Path) -> AudioBuffer:
    """Read a WAV file as mono float32.

    Multi-channel input is averaged to mono rather than refused: a caller
    checking whether VoxForge generated a stereo file should get an answer, not
    a format complaint.
    """
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())

    if width != 2:
        raise ValueError(f"{path}: expected 16-bit audio, found {width * 8}-bit")

    interleaved = np.frombuffer(raw, dtype="<i2").astype(np.float32) / _INT16_PEAK
    if channels > 1:
        usable = (len(interleaved) // channels) * channels
        interleaved = interleaved[:usable].reshape(-1, channels).mean(axis=1)

    return AudioBuffer(samples=np.ascontiguousarray(interleaved), sample_rate=rate)


def write_wav(path: Path, buffer: AudioBuffer) -> None:
    """Write mono 16-bit PCM.

    Clipped rather than normalised. Normalising would silently change the level
    of everything written, which for a watermarked signal also changes what the
    detector sees; clipping is loud and localised.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(buffer.samples, -1.0, 1.0)
    pcm = np.round(clipped * _INT16_PEAK).astype("<i2")

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(buffer.sample_rate)
        handle.writeframes(pcm.tobytes())
