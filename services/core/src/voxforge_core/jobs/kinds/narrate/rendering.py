"""Stages 2 and 3 of ``narrate``: speak every unit, then write the chapters.

**render** speaks a unit at a time and commits after each, ADR-016's
per-item checkpoint: a ``kill -9`` costs the paragraph being spoken. Pieces
are named by their speech address (``lines.speak``), so a resumed or repeated
render finds what it already has, and an edited book re-speaks only what
changed. A piece at a rate other than the book's is resampled once, and the
result is kept by the same address.

**assemble** writes each chapter's WAV, named by the chapter's address
(``longform.assembly``), so a chapter whose pieces did not change is not
written again.
"""

from __future__ import annotations

import time
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.lines import speak
from voxforge_core.jobs.kinds.narrate.common import (
    KIND,
    NarrateServices,
    Voices,
    work_dir,
)
from voxforge_core.longform.assembly import (
    BOOK_SAMPLE_RATE_HZ,
    Piece,
    chapter_address,
    write_chapter,
)

__all__ = ["assemble", "assemble_address", "render", "render_address"]

#: How often progress over pieces that already exist is recorded. Recording
#: is a committed write, about 50 ms on Windows; once per piece made an
#: unchanged hour-long book take 40 s to check.
_SKIP_REPORT_S = 0.5


def _shape(path: Path) -> tuple[int, int]:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes(), handle.getframerate()


def _units(previous: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [unit for chapter in previous["chapters"] for unit in chapter["units"]]


def render(
    services: NarrateServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Speak each unit not already on disk, committing after each."""
    synthesis = services.synthesis_or_raise()
    cast = {
        speaker: str(voice["profile_id"]) for speaker, voice in previous["cast"].items()
    }
    voices = Voices(synthesis, cast)
    work = work_dir(context)
    units = _units(previous)
    context.declare_items(len(units))

    pieces: list[list[Any]] = []
    spoken_now = 0
    reported = time.monotonic()
    for position, unit in enumerate(units):
        context.check_cancelled()
        plan = voices.plan_for(str(unit["speaker"]))
        settings = {k: float(v) for k, v in dict(unit["settings"]).items()}
        before = work / "speech" / f"{str(unit['address'])[:32]}.wav"
        existed = before.is_file()
        spoken = speak(synthesis, plan, str(unit["text"]), settings, work)
        spoken_now += not existed

        path = spoken.path
        frames, rate = _shape(path)
        if rate != BOOK_SAMPLE_RATE_HZ:
            resampled = work / "rate" / f"{spoken.address[:32]}.wav"
            if not resampled.is_file():
                services.media.retime(
                    path, resampled, speed=1.0, sample_rate_hz=BOOK_SAMPLE_RATE_HZ
                )
            path = resampled
            frames, _rate = _shape(path)
        pieces.append([str(path), frames, spoken.address, bool(unit["title"])])
        # A spoken piece is always recorded: that is the checkpoint a resume
        # is measured against. Pieces that were already there are found again
        # by address on resume, so their progress is only for the progress bar.
        now = time.monotonic()
        last = position + 1 == len(units)
        if not existed or last or now - reported >= _SKIP_REPORT_S:
            context.progress(position + 1)
            reported = now

    context.log(
        f"spoke {spoken_now} piece(s); {len(units) - spoken_now} already existed"
    )
    return {**dict(previous), "pieces": pieces, "spoken": spoken_now}


def render_address(context: JobContext, previous: Mapping[str, Any]) -> str:
    """Render depends on exactly the units' addresses."""
    return stage_address(
        job_kind=KIND,
        stage_name="render",
        inputs={"units": [u["address"] for u in _units(previous)]},
    )


def assemble(
    _services: NarrateServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Write each chapter's WAV unless one with its address exists."""
    work = work_dir(context)
    mark = bool(previous["mark"])
    flat = [
        Piece(Path(p[0]), int(p[1]), str(p[2]), bool(p[3])) for p in previous["pieces"]
    ]
    context.declare_items(len(previous["chapters"]))

    chapters: list[dict[str, Any]] = []
    written = 0
    cursor = 0
    for position, chapter in enumerate(previous["chapters"]):
        context.check_cancelled()
        count = len(chapter["units"])
        pieces = flat[cursor : cursor + count]
        cursor += count
        address = chapter_address(pieces, mark=mark)
        destination = work / "chapters" / f"{address[:32]}.wav"
        if destination.is_file():
            frames, _rate = _shape(destination)
        else:
            frames = write_chapter(destination, pieces, mark=mark)
            written += 1
        chapters.append(
            {
                "title": chapter["title"],
                "path": str(destination),
                "frames": frames,
                "address": address,
            }
        )
        context.progress(position + 1)

    context.log(f"wrote {written} chapter(s); {len(chapters) - written} unchanged")
    return {
        key: value
        for key, value in previous.items()
        if key not in {"chapters", "pieces"}
    } | {"chapters": chapters, "written": written}


def assemble_address(context: JobContext, previous: Mapping[str, Any]) -> str:
    """Assembly depends on the pieces, the chapter split and the watermark."""
    return stage_address(
        job_kind=KIND,
        stage_name="assemble",
        inputs={
            "pieces": [p[2] for p in previous.get("pieces", [])],
            "split": [len(c["units"]) for c in previous.get("chapters", [])],
            "mark": bool(previous.get("mark")),
        },
    )
