"""Laying fitted lines out on the dub's voice track.

Two decisions here, both about a film's length rather than a clip's:

- **The track is streamed to disk, never held whole.** Two hours at 44.1 kHz
  is over a gigabyte of float samples, and the watermark's framing would
  multiply that several times. So the writer walks the lines in order,
  writing silence up to each one and then the line itself.
- **Each line is marked on its own**, which bounds memory by the longest
  line rather than by the film. The silence between lines cannot carry a
  mark anyway. Each line starts on the watermark's hop grid and continues
  the track's chip sequence, so the detector sees one marked signal, exactly
  as if the track had been marked whole (ADR-009, ADR-022).

A line that overflowed its shot would start talking over the next one. Two
voices at once is worse than a late line, so the next line is **pushed back**
instead, and the delay is returned for the review UI to show beside the
overflow that caused it.
"""

from __future__ import annotations

import wave
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import read_wav

__all__ = ["Line", "Placement", "schedule", "write_timeline"]

_INT16_PEAK = 32767
_HOP = watermark.HOP_SAMPLES
#: Silence is written in blocks of this many frames, so a long gap costs a
#: few small writes rather than one allocation the size of the gap.
_SILENCE_BLOCK = 1 << 16


@dataclass(frozen=True, slots=True)
class Line:
    """One fitted line, where it should start, and how long it is."""

    index: int
    path: Path
    start_s: float
    duration_s: float


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a line actually starts on the track."""

    line: Line
    start_s: float

    @property
    def delayed_s(self) -> float:
        """How late the line is, because the one before it ran over."""
        return self.start_s - self.line.start_s


def schedule(lines: Sequence[Line]) -> list[Placement]:
    """Place lines in time order, pushing back any that would overlap."""
    placements: list[Placement] = []
    free_from = 0.0
    for line in sorted(lines, key=lambda item: (item.start_s, item.index)):
        start = max(line.start_s, free_from)
        placements.append(Placement(line, start))
        free_from = start + line.duration_s
    return placements


def write_timeline(
    destination: Path,
    placements: Sequence[Placement],
    *,
    total_s: float,
    sample_rate: int,
    mark: bool,
) -> float:
    """Write the voice track as 16-bit mono WAV, returning its duration.

    At least ``total_s`` long, so the mix lines up with the source. Longer
    if the last line runs past the end. Written beside ``destination`` and
    renamed, so a kill mid-write leaves no track a resume would trust.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f".{destination.name}.part")
    cursor = 0
    with wave.open(str(partial), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)

        for placement in placements:
            cursor = _silence(
                handle, _on_grid(placement.start_s, sample_rate, cursor), cursor
            )
            audio = read_wav(placement.line.path)
            if audio.sample_rate != sample_rate:
                raise ValueError(
                    f"{placement.line.path} is {audio.sample_rate} Hz; stage 8 "
                    f"should have written it at {sample_rate} Hz"
                )
            if mark:
                audio = watermark.embed(audio, first_frame=cursor // _HOP)
            pcm = np.round(np.clip(audio.samples, -1.0, 1.0) * _INT16_PEAK)
            handle.writeframes(pcm.astype("<i2").tobytes())
            cursor += audio.frames

        cursor = _silence(handle, round(total_s * sample_rate), cursor)

    partial.replace(destination)
    return cursor / sample_rate


def _on_grid(start_s: float, sample_rate: int, cursor: int) -> int:
    """The frame a line starts on: the nearest hop boundary not before ``cursor``.

    Every line starts on the watermark's hop grid, so the track detects as one
    marked signal (``watermark.HOP_SAMPLES``). The shift is under one hop,
    11.6 ms at 44.1 kHz, which is below what anyone hears as a late line.
    """
    wanted = round(start_s * sample_rate / _HOP) * _HOP
    earliest = -(-cursor // _HOP) * _HOP
    return max(wanted, earliest)


def _silence(handle: wave.Wave_write, until: int, cursor: int) -> int:
    """Write zeros from ``cursor`` up to frame ``until``; return the new cursor."""
    while cursor < until:
        count = min(_SILENCE_BLOCK, until - cursor)
        handle.writeframes(b"\0\0" * count)
        cursor += count
    return cursor
