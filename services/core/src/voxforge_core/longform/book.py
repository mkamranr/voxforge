"""A book: chapters of paragraphs, each said by someone (ADR-026).

Plain frozen data, with no database and no audio in sight. Importers produce
it, the script dialect reads and writes it, and the ``narrate`` job renders
it. The rules that keep it renderable live here, applied by :func:`make_book`
whoever builds one, so a paragraph is never empty, never holds a newline, and
is never so long that losing it to a crash costs minutes.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

__all__ = [
    "MAX_PARAGRAPH_CHARS",
    "NARRATOR",
    "SPEAKER_PATTERN",
    "Book",
    "Chapter",
    "Paragraph",
    "make_book",
    "normalise_text",
    "split_long",
]

#: Who says a paragraph with no speaker tag, and every chapter title.
NARRATOR = "narrator"
#: A speaker's name: what ``@name:`` accepts in a script.
SPEAKER_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
#: Longer paragraphs are split at sentence ends. A thousand characters is
#: about a minute of speech: the most a crash should cost.
MAX_PARAGRAPH_CHARS = 1000

_WHITESPACE = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?…»”\"'])\s+")


@dataclass(frozen=True, slots=True)
class Paragraph:
    """One spoken unit: the durable unit of rendering."""

    text: str
    speaker: str = NARRATOR
    #: A direction note in M7's vocabulary, or None.
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Chapter:
    """A titled run of paragraphs. The title is read aloud first."""

    title: str
    paragraphs: tuple[Paragraph, ...] = ()


@dataclass(frozen=True, slots=True)
class Book:
    """What a script describes."""

    title: str
    author: str = ""
    chapters: tuple[Chapter, ...] = field(default_factory=tuple)

    @property
    def speakers(self) -> list[str]:
        """Everyone who speaks, the narrator first, then in order of first line."""
        seen = [NARRATOR]
        for chapter in self.chapters:
            for paragraph in chapter.paragraphs:
                if paragraph.speaker not in seen:
                    seen.append(paragraph.speaker)
        return seen

    @property
    def paragraph_count(self) -> int:
        """How many paragraphs, chapter titles not counted."""
        return sum(len(chapter.paragraphs) for chapter in self.chapters)


def normalise_text(text: str) -> str:
    """Runs of whitespace, newlines included, as one space; trimmed."""
    return _WHITESPACE.sub(" ", text).strip()


def split_long(text: str, limit: int = MAX_PARAGRAPH_CHARS) -> list[str]:
    """``text`` cut at sentence ends into pieces of at most ``limit`` characters.

    A single sentence longer than the limit is cut at the last space before
    it, because a PDF with no punctuation is still a book someone wants read.
    """
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > limit:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece]


def _clean_note(note: str | None) -> str | None:
    """A note as the script can hold it: one line, no brackets, or None."""
    if note is None:
        return None
    return normalise_text(note.replace("(", " ").replace(")", " ")) or None


def make_book(
    title: str,
    author: str,
    chapters: Iterable[tuple[str, Iterable[Paragraph]]],
) -> Book:
    """A book from rough parts, with every rule above applied.

    Text and notes are normalised (a note loses any brackets, which the
    script cannot hold), empty paragraphs and empty untitled chapters are
    dropped, and long paragraphs are split, each piece keeping its speaker and
    note.
    """
    built: list[Chapter] = []
    for chapter_title, paragraphs in chapters:
        kept: list[Paragraph] = []
        for paragraph in paragraphs:
            text = normalise_text(paragraph.text)
            note = _clean_note(paragraph.note)
            kept.extend(
                Paragraph(piece, paragraph.speaker, note)
                for piece in split_long(text)
                if piece
            )
        name = normalise_text(chapter_title)
        if kept or name:
            built.append(Chapter(name, tuple(kept)))
    return Book(
        normalise_text(title) or "Untitled", normalise_text(author), tuple(built)
    )
