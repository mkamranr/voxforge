"""Stage 1 of ``narrate``: what will be said, by whom, and how (ADR-026).

Everything that can make a render fail is found here, before an engine has
spoken: a speaker with no voice, a voice whose model is missing, a watermark
disabled without a reason. A ten-hour book that fails in hour three for a
reason knowable in the first second is the failure this stage exists for.

Each unit's speech address is computed with the function dubbing uses
(``lines.speech_address_for``), so the same sentence in the same voice is the
same piece whichever project asked for it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

from voxforge_core.directing.rules import compile_rules
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.lines import delivery, speech_address_for
from voxforge_core.jobs.kinds.narrate.common import NarrateServices, Voices
from voxforge_core.longform.book import NARRATOR
from voxforge_core.longform.store import get_book, missing_cast

__all__ = ["plan"]


def _settings(note: str | None) -> tuple[dict[str, float], list[str]]:
    """A note's synthesis settings, and the words in it that did nothing."""
    if not note:
        return {}, []
    direction = compile_rules(note)
    settings, _ceiling = delivery(dataclasses.asdict(direction))
    return settings, list(direction.ignored)


def plan(
    services: NarrateServices, context: JobContext, _previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Snapshot the book and resolve every voice."""
    book_id = str(context.request["book_id"])
    record = get_book(services.db, book_id)
    if record is None:
        raise LookupError(f"no book with id {book_id}")
    if not record.watermark and not (record.watermark_disabled_reason or "").strip():
        raise ValueError("watermarking is off with no recorded reason (spec §6.2)")
    book = record.book
    if book.paragraph_count == 0:
        raise ValueError("the book has no paragraphs to read")
    missing = missing_cast(book, record.cast)
    if missing:
        raise LookupError(
            f"no voice for {', '.join(missing)}. Give each speaker a voice "
            "in the cast before rendering."
        )

    voices = Voices(services.synthesis_or_raise(), record.cast)
    ignored: list[str] = []
    chapters: list[dict[str, Any]] = []
    for chapter in book.chapters:
        units: list[dict[str, Any]] = []
        if chapter.title:
            units.append(
                {
                    "speaker": NARRATOR,
                    "text": chapter.title,
                    "settings": {},
                    "address": speech_address_for(
                        voices.plan_for(NARRATOR), chapter.title, {}
                    ),
                    "title": True,
                }
            )
        for paragraph in chapter.paragraphs:
            settings, unknown = _settings(paragraph.note)
            ignored.extend(unknown)
            units.append(
                {
                    "speaker": paragraph.speaker,
                    "text": paragraph.text,
                    "settings": settings,
                    "address": speech_address_for(
                        voices.plan_for(paragraph.speaker), paragraph.text, settings
                    ),
                    "title": False,
                }
            )
        if units:
            chapters.append({"title": chapter.title, "units": units})

    if ignored:
        context.log(
            "direction words with no effect: " + ", ".join(sorted(set(ignored))),
            level="warning",
        )
    total = sum(len(chapter["units"]) for chapter in chapters)
    context.log(f"{len(chapters)} chapter(s), {total} piece(s) to speak")
    return {
        "book_id": book_id,
        "title": book.title,
        "author": book.author,
        "cover_path": record.cover_path,
        "mark": record.watermark,
        "watermark_disabled_reason": record.watermark_disabled_reason,
        "cast": voices.describe(),
        "chapters": chapters,
    }
