"""Writing a dub's segments to the database.

Its own module because the rule it enforces is not obvious from a call site:
**a human edit survives a re-run**. The pipeline regenerates segments every
time it runs, and the first version of this deleted the rows and re-inserted
them, which would have thrown away exactly the wording someone had gone to the
trouble of fixing.

So this upserts by index, and treats an edited row's adapted text as the
authority. Everything else about that row -- timings, source text, the literal
translation, the critique -- is still refreshed, because those describe what
the pipeline produced and only the adaptation was overridden.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.addressing import content_address
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub, DubSegment

__all__ = [
    "edited_texts",
    "record_fit",
    "record_output",
    "save_segments",
    "segment_address",
]


def segment_address(text: str, target_language: str) -> str:
    """What identifies one translated line.

    Source text and target language only -- deliberately not the segment's
    index. An address that moved when segments shifted would defeat the reuse
    it exists for, and keying on the source text alone is also exactly the
    translation memory spec §3 asks for: the same line said twice translates
    once.
    """
    return content_address(text=text, engine_id="dub", engine_voice_id=target_language)


def _optional(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    return str(value) if value else None


def save_segments(
    db: DbEngine,
    dub_id: str,
    rows: Sequence[Mapping[str, Any]],
    target_language: str,
    source_language: str | None = None,
) -> None:
    """Upsert ``rows`` as the segments of ``dub_id``.

    Does nothing if the project has gone: a job can outlive the thing it was
    started for, and that is not a reason to fail a finished pipeline.
    """
    with session_scope(db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            return

        if source_language:
            project.source_language = source_language

        existing = {
            row.index: row
            for row in session.scalars(
                select(DubSegment).where(DubSegment.dub_id == dub_id)
            )
        }

        for row in rows:
            index = int(row["index"])
            text = str(row["text"])
            segment = existing.pop(index, None)

            if segment is None:
                segment = DubSegment(dub_id=dub_id, index=index)
                session.add(segment)

            segment.start_seconds = float(row["start_s"])
            segment.end_seconds = float(row["end_s"])
            segment.source_text = str(row.get("source_text", text))
            segment.speaker = str(row.get("speaker", "speaker-1"))
            segment.content_address = segment_address(
                segment.source_text, target_language
            )
            segment.literal_text = _optional(row, "literal_text")
            segment.critique = _optional(row, "critique")

            # The one field a re-run may not touch. `edited` is the whole
            # reason that flag exists.
            if not segment.edited:
                segment.adapted_text = _optional(row, "adapted_text")

        # Segments the pipeline no longer produces. Re-segmentation can
        # genuinely shorten a dub, and leaving orphans would show lines the
        # transcript no longer contains.
        for stale in existing.values():
            session.delete(stale)


def edited_texts(db: DbEngine, dub_id: str) -> dict[int, str]:
    """The wording a human set, by segment index.

    Stage 7 speaks these instead of what stage 6 produced. Without this the
    edit would survive in the database and in the subtitles, and the dub
    would say something else -- the review UI's whole promise, broken
    audibly.
    """
    with session_scope(db) as session:
        rows = session.scalars(
            select(DubSegment).where(
                DubSegment.dub_id == dub_id, DubSegment.edited.is_(True)
            )
        )
        return {row.index: row.adapted_text for row in rows if row.adapted_text}


def record_fit(db: DbEngine, dub_id: str, fitted: Mapping[int, float]) -> None:
    """Store each segment's duration after stage 8, by index."""
    with session_scope(db) as session:
        for row in session.scalars(
            select(DubSegment).where(DubSegment.dub_id == dub_id)
        ):
            if row.index in fitted:
                row.fitted_seconds = fitted[row.index]


def record_output(db: DbEngine, dub_id: str, path: Path) -> None:
    """Store where stage 9 wrote the dubbed file."""
    with session_scope(db) as session:
        project = session.get(Dub, dub_id)
        if project is not None:
            project.output_path = str(path)
