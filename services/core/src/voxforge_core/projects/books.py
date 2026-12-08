"""A book as ``project.json`` and ``script.txt``, and back (ADR-030).

The script is stored as written (ADR-026), so a diff of two exports is a diff
of the book. The cast maps character names to voice ids, rewritten to local
ids on import. The export path is not carried: it is rebuilt from pieces.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.orm import Session

from voxforge_core.db.books import BookProject

__all__ = ["book_from_project", "book_to_project", "book_voice_ids"]

BOOK_FIELDS: Final = (
    "title",
    "author",
    "source_kind",
    "source_label",
    "import_notes",
    "watermark",
    "watermark_disabled_reason",
)


def _cast(book: BookProject) -> dict[str, str]:
    loaded = json.loads(book.cast_json or "{}")
    return (
        {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}
    )


def book_voice_ids(book: BookProject) -> set[str]:
    """Every profile the cast names."""
    return set(_cast(book).values())


def book_to_project(book: BookProject, cover: str | None) -> dict[str, Any]:
    """The stored form of ``book``, beside its script; ``cover`` is an entry."""
    return {
        "book": {name: getattr(book, name) for name in BOOK_FIELDS}
        | {"cast": _cast(book), "cover_media": cover},
    }


def book_from_project(
    session: Session,
    data: Mapping[str, Any],
    script: str,
    voices: Mapping[str, str],
) -> str:
    """Create the book; returns its id. The caller places the cover."""
    stored = data["book"]
    cast: dict[str, str] = {}
    for character, voice in dict(stored.get("cast", {})).items():
        if voice not in voices:
            raise ValueError(
                f"the cast names voice {voice}, which the project does not carry"
            )
        cast[str(character)] = voices[voice]
    book = BookProject(
        **{name: stored.get(name) for name in BOOK_FIELDS if name in stored},
        script=script,
        cast_json=json.dumps(cast, sort_keys=True),
    )
    session.add(book)
    session.flush()
    return book.id
