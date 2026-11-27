"""Patching the persistent voice track in place (ADR-023).

A re-dub changes a few lines of a track that can be two hours long. Writing
the whole track again takes about 53 s on the reference machine, against a
five-second budget, so this rewrites only the frames that changed.

The track is 16-bit mono PCM, so a line's region is a byte range at a known
offset. A patch:

1. resizes the file if the track got longer or shorter, and fixes the two
   sizes in the header;
2. clears to silence every old region of a line that moved, changed or went;
3. writes every new region of a line that moved or changed.

Lines never overlap (the layout pushes them back), so clearing old regions
can never touch a line that stayed put. The result is byte-identical to what
``write_timeline`` would write from scratch, and the tests hold it to that.

**The writes are not atomic.** A reader can see a half-written region for
the few milliseconds a patch takes. ADR-023 accepts that: the review screen
fetches again after the re-dub, and the export only reads a finished track.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from voxforge_core.dubbing.timeline import Slot, render_line, track_frames

__all__ = ["Region", "TrackPatch", "patch_track", "pcm_layout"]

_BYTES_PER_FRAME = 2
_ZERO_BLOCK = 1 << 20


@dataclass(frozen=True, slots=True)
class Region:
    """The frames one line occupies on the track."""

    frame: int
    frames: int


@dataclass(frozen=True, slots=True)
class TrackPatch:
    """What a patch did."""

    #: Lines written, in track order.
    rewritten: list[int]
    #: Lines whose old region was cleared because they are gone.
    removed: list[int]
    #: The track's length afterwards, in frames.
    frames: int


def pcm_layout(handle: BinaryIO) -> tuple[int, int]:
    """The byte offset of the PCM data and its length in bytes.

    Walks the RIFF chunks rather than assuming a 44-byte header, so a track
    some other tool rewrote with extra chunks is still patched correctly.
    """
    handle.seek(0)
    head = handle.read(12)
    if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    while True:
        chunk = handle.read(8)
        if len(chunk) < 8:
            raise ValueError("no data chunk in the track")
        name, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
        if name == b"data":
            return handle.tell(), size
        handle.seek(size + (size & 1), os.SEEK_CUR)


def _resize(handle: BinaryIO, offset: int, old_bytes: int, new_bytes: int) -> None:
    if new_bytes == old_bytes:
        return
    if new_bytes > old_bytes:
        handle.seek(offset + old_bytes)
        _zeros(handle, new_bytes - old_bytes)
    handle.truncate(offset + new_bytes)
    handle.seek(4)
    handle.write(struct.pack("<I", offset + new_bytes - 8))
    handle.seek(offset - 4)
    handle.write(struct.pack("<I", new_bytes))


def _zeros(handle: BinaryIO, count: int) -> None:
    while count > 0:
        block = min(count, _ZERO_BLOCK)
        handle.write(b"\0" * block)
        count -= block


def patch_track(
    path: Path,
    *,
    old: Mapping[int, Region],
    slots: Sequence[Slot],
    rewrite: Collection[int],
    total_s: float,
    sample_rate: int,
    mark: bool,
) -> TrackPatch:
    """Bring the track at ``path`` up to ``slots``, touching only what changed.

    ``old`` is where each line sat before. ``rewrite`` names lines whose audio
    changed even if their region did not; a line whose region moved is
    rewritten whether named or not.
    """
    new = {slot.line.index: slot for slot in slots}
    moved = {
        index
        for index, slot in new.items()
        if old.get(index) != Region(slot.frame, slot.line.frames)
    }
    changed = moved | (set(rewrite) & new.keys())
    removed = sorted(set(old) - set(new))
    total = track_frames(slots, total_s, sample_rate)

    with path.open("r+b") as handle:
        offset, size = pcm_layout(handle)
        _resize(handle, offset, size, total * _BYTES_PER_FRAME)
        for index in sorted(changed | set(removed)):
            region = old.get(index)
            if region is None:
                continue
            start = min(region.frame, total)
            stop = min(region.frame + region.frames, total)
            if stop > start:
                handle.seek(offset + start * _BYTES_PER_FRAME)
                _zeros(handle, (stop - start) * _BYTES_PER_FRAME)
        ordered = sorted((new[index] for index in changed), key=lambda s: s.frame)
        for slot in ordered:
            handle.seek(offset + slot.frame * _BYTES_PER_FRAME)
            handle.write(render_line(slot, sample_rate, mark=mark))
        handle.flush()
        os.fsync(handle.fileno())

    return TrackPatch(
        rewritten=[slot.line.index for slot in ordered],
        removed=removed,
        frames=total,
    )
