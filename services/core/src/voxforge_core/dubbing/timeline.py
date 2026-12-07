"""Laying fitted lines out on the dub's voice track.

Three decisions here, all about a film's length rather than a clip's:

- **The track is streamed to disk, never held whole.** Two hours at 44.1 kHz
  is over a gigabyte of float samples, and the watermark's framing would
  multiply that several times. So the writer walks the lines in order,
  writing silence up to each one and then the line itself.
- **Each line is marked on its own**, which bounds memory by the longest
  line rather than by the film. The silence between lines cannot carry a
  mark anyway. Each line starts on the watermark's hop grid and continues
  the track's chip sequence, so the detector sees one marked signal, exactly
  as if the track had been marked whole (ADR-009, ADR-022).
- **Placement is computed in frames, by one function.** A re-dub patches the
  track in place (ADR-023), and a patched track has to be the same bytes a
  full build would have written. Two layouts that agreed to within a
  rounding error would not be.

A line that overflowed its shot would start talking over the next one. Two
voices at once is worse than a late line, so the next line is **pushed back**
instead, and the delay is returned for the review UI to show beside the
overflow that caused it.

Every line fades in and out over 10 ms as it is rendered. That is the
crossfade repair: a region rewritten by a re-dub meets silence or a faded
edge on either side, so it cannot click against its neighbours.
"""

from __future__ import annotations

import wave
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import read_wav

__all__ = [
    "FADE_S",
    "Line",
    "Slot",
    "layout",
    "render_line",
    "track_frames",
    "write_timeline",
]

_INT16_PEAK = 32767
_HOP = watermark.HOP_SAMPLES
#: Silence is written in blocks of this many frames, so a long gap costs a
#: few small writes rather than one allocation the size of the gap.
_SILENCE_BLOCK = 1 << 16
#: The fade at each edge of every line.
FADE_S = 0.010


@dataclass(frozen=True, slots=True)
class Line:
    """One fitted line, where it was said, and how many frames it has."""

    index: int
    path: Path
    start_s: float
    frames: int


@dataclass(frozen=True, slots=True)
class Slot:
    """Where a line sits on the track, in frames."""

    line: Line
    frame: int
    #: Where it would sit if nothing before it had run over.
    wanted: int

    @property
    def end(self) -> int:
        """The first frame after the line."""
        return self.frame + self.line.frames

    def delayed_s(self, sample_rate: int) -> float:
        """How late the line is because the one before it ran over."""
        return (self.frame - self.wanted) / sample_rate


def layout(lines: Sequence[Line], sample_rate: int) -> list[Slot]:
    """Place lines in time order on the hop grid, pushing back overlaps.

    Each line starts on the hop boundary nearest to where it was said, unless
    the line before it is still speaking, in which case it starts on the first
    boundary after that line ends. The snap is under one hop, 11.6 ms at
    44.1 kHz, which no one hears as a late line.
    """
    slots: list[Slot] = []
    cursor = 0
    for line in sorted(lines, key=lambda item: (item.start_s, item.index)):
        wanted = round(line.start_s * sample_rate / _HOP) * _HOP
        earliest = -(-cursor // _HOP) * _HOP
        frame = max(wanted, earliest)
        slots.append(Slot(line, frame, wanted))
        cursor = frame + line.frames
    return slots


def track_frames(slots: Sequence[Slot], total_s: float, sample_rate: int) -> int:
    """The track's length: the source's, or longer if the last line runs on."""
    last = max((slot.end for slot in slots), default=0)
    return max(round(total_s * sample_rate), last)


def render_line(slot: Slot, sample_rate: int, *, mark: bool) -> bytes:
    """One line as 16-bit PCM, marked for its position and faded at its edges.

    The same bytes whether a full build or a patch writes them, which is what
    lets a patched track be compared with a fresh one.
    """
    audio = read_wav(slot.line.path)
    if audio.sample_rate != sample_rate:
        raise ValueError(
            f"{slot.line.path} is {audio.sample_rate} Hz; stage 8 "
            f"should have written it at {sample_rate} Hz"
        )
    if audio.frames != slot.line.frames:
        raise ValueError(
            f"{slot.line.path} has {audio.frames} frames, but was laid out "
            f"with {slot.line.frames}; it changed after the layout was made"
        )
    if mark:
        audio = watermark.embed(audio, first_frame=slot.frame // _HOP)
    samples = np.array(audio.samples, dtype=np.float32, copy=True)
    fade = min(round(FADE_S * sample_rate), len(samples) // 2)
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, endpoint=False, dtype=np.float32)
        samples[:fade] *= ramp
        samples[-fade:] *= ramp[::-1]
    pcm = np.round(np.clip(samples, -1.0, 1.0) * _INT16_PEAK)
    return pcm.astype("<i2").tobytes()


def write_timeline(
    destination: Path,
    slots: Sequence[Slot],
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
    try:
        with wave.open(str(partial), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            for slot in sorted(slots, key=lambda item: item.frame):
                cursor = _silence(handle, slot.frame, cursor)
                handle.writeframes(render_line(slot, sample_rate, mark=mark))
                cursor = slot.end
            cursor = _silence(handle, track_frames(slots, total_s, sample_rate), cursor)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise

    partial.replace(destination)
    return cursor / sample_rate


def _silence(handle: wave.Wave_write, until: int, cursor: int) -> int:
    """Write zeros from ``cursor`` up to frame ``until``; return the new cursor."""
    while cursor < until:
        count = min(_SILENCE_BLOCK, until - cursor)
        handle.writeframes(b"\0\0" * count)
        cursor += count
    return cursor
