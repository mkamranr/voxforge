"""Laying a chapter's speech out in time, and describing the book's chapters.

A chapter is its title, then its paragraphs, with set pauses between. It is
written with dubbing's timeline writer (``dubbing.timeline``), so it streams
to disk and marks each paragraph on the watermark's hop grid. Every chapter
is padded to a whole watermark period, so chapters joined end to end carry
one unbroken chip sequence, though each was marked from its own frame 0.

A chapter's file is named by its address: an edit to one paragraph changes
one chapter's address, and only that chapter is written again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from voxforge_core.audio import watermark
from voxforge_core.dubbing.timeline import Line, Slot, write_timeline

__all__ = [
    "BOOK_SAMPLE_RATE_HZ",
    "PERIOD_FRAMES",
    "Pauses",
    "Piece",
    "chapter_address",
    "chapter_layout",
    "ffmetadata",
    "write_chapter",
]

#: Piper's medium voices speak at this rate; a piece at another is resampled.
BOOK_SAMPLE_RATE_HZ = 22_050
#: One watermark chip period, in frames. Chapter lengths are multiples of it.
PERIOD_FRAMES = watermark.HOP_SAMPLES * watermark.CHIP_PERIOD_HOPS
_HOP = watermark.HOP_SAMPLES
#: Part of every chapter address: bump it when the layout rules change.
_SCHEME = 1


@dataclass(frozen=True, slots=True)
class Pauses:
    """Silences, in seconds (ADR-026)."""

    lead: float = 0.5
    after_title: float = 1.2
    between: float = 0.6
    tail: float = 2.0


@dataclass(frozen=True, slots=True)
class Piece:
    """One rendered unit of a chapter, at the book's rate."""

    path: Path
    frames: int
    #: The speech address it was rendered under.
    address: str
    title: bool = False


def _frames(seconds: float, rate: int) -> int:
    return round(seconds * rate)


def _on_grid(frame: int) -> int:
    return -(-frame // _HOP) * _HOP


def chapter_layout(
    pieces: Sequence[Piece],
    *,
    sample_rate: int = BOOK_SAMPLE_RATE_HZ,
    pauses: Pauses = Pauses(),  # noqa: B008 - frozen, so a shared default is safe
) -> tuple[list[Slot], int]:
    """Where each piece starts, and the chapter's padded length, in frames."""
    slots: list[Slot] = []
    cursor = _frames(pauses.lead, sample_rate)
    for index, piece in enumerate(pieces):
        if index:
            gap = pauses.after_title if pieces[index - 1].title else pauses.between
            cursor += _frames(gap, sample_rate)
        frame = _on_grid(cursor)
        line = Line(
            index=index,
            path=piece.path,
            start_s=frame / sample_rate,
            frames=piece.frames,
        )
        slots.append(Slot(line, frame, frame))
        cursor = frame + piece.frames
    end = cursor + _frames(pauses.tail, sample_rate)
    total = -(-end // PERIOD_FRAMES) * PERIOD_FRAMES
    return slots, total


def chapter_address(
    pieces: Sequence[Piece],
    *,
    mark: bool,
    sample_rate: int = BOOK_SAMPLE_RATE_HZ,
    pauses: Pauses = Pauses(),  # noqa: B008 - frozen
) -> str:
    """What a chapter's audio depends on: its pieces, in order, and the rules."""
    payload = json.dumps(
        {
            "v": _SCHEME,
            "pieces": [[p.address, p.title] for p in pieces],
            "mark": mark,
            "rate": sample_rate,
            "pauses": [pauses.lead, pauses.after_title, pauses.between, pauses.tail],
        },
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def write_chapter(
    destination: Path,
    pieces: Sequence[Piece],
    *,
    mark: bool,
    sample_rate: int = BOOK_SAMPLE_RATE_HZ,
    pauses: Pauses = Pauses(),  # noqa: B008 - frozen
) -> int:
    """Write a chapter as 16-bit mono WAV; returns its length in frames."""
    slots, total = chapter_layout(pieces, sample_rate=sample_rate, pauses=pauses)
    write_timeline(
        destination,
        slots,
        total_s=total / sample_rate,
        sample_rate=sample_rate,
        mark=mark,
    )
    return total


def _escape(value: str) -> str:
    """Escape for ffmetadata: equals, semicolon, hash, backslash, newline."""
    out = value
    for char in ("\\", "=", ";", "#", "\n"):
        out = out.replace(char, "\\" + char)
    return out


def ffmetadata(
    title: str,
    author: str,
    chapters: Sequence[tuple[str, int]],
    *,
    sample_rate: int = BOOK_SAMPLE_RATE_HZ,
) -> str:
    """An ffmpeg metadata file: the book's tags and its chapter markers.

    ``chapters`` is (title, length in frames) in order. Times are in
    milliseconds, the precision audiobook players show.
    """
    lines = [
        ";FFMETADATA1",
        f"title={_escape(title)}",
        f"album={_escape(title)}",
        f"artist={_escape(author)}",
        f"album_artist={_escape(author)}",
        "genre=Audiobook",
    ]
    start = 0
    for position, (name, frames) in enumerate(chapters):
        end = start + frames
        lines += [
            "",
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={round(start * 1000 / sample_rate)}",
            f"END={round(end * 1000 / sample_rate)}",
            f"title={_escape(name or f'Chapter {position + 1}')}",
        ]
        start = end
    return "\n".join(lines) + "\n"
