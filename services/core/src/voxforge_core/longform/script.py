"""The script dialect: a book as text a person edits (ADR-026).

::

    ---
    title: The Lighthouse
    author: A. Writer
    ---

    # Chapter One

    The lamp had not been lit for thirty years.

    @mara: Then who lit it last night?

    @tom(whisper, slower): Nobody we would want to meet.

:func:`render` writes the canonical form and :func:`parse` reads it back, so
``parse(render(book)) == book`` for every book :func:`make_book` can build.
Errors carry the line they were found on, because a script is edited by hand
and "invalid script" with no line is no help with a novel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voxforge_core.longform.book import (
    NARRATOR,
    SPEAKER_PATTERN,
    Book,
    Paragraph,
    make_book,
)

__all__ = ["ScriptError", "parse", "render"]

_FENCE = "---"
_HEADING = re.compile(r"^#(?:\s+(.*))?$")
_TAG = re.compile(r"^@([A-Za-z0-9][A-Za-z0-9_-]{0,31})(?:\(([^()]*)\))?:(.*)$")
_META = re.compile(r"^([a-z]+)\s*:\s*(.*)$")
_META_KEYS = ("title", "author")
#: A paragraph starting with one of these is escaped with a backslash.
_SPECIAL = ("@", "#", "\\", _FENCE)


class ScriptError(ValueError):
    """The script cannot be read. ``line`` is one-based."""

    def __init__(self, line: int, message: str) -> None:
        """Say what is wrong where."""
        super().__init__(f"line {line}: {message}")
        self.line = line
        self.message = message


@dataclass
class _Draft:
    """A paragraph being gathered, and the line it started on."""

    line: int
    lines: list[str]


def _front_matter(lines: list[str]) -> tuple[dict[str, str], int]:
    """The metadata, and the index of the first line after it."""
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or lines[first].strip() != _FENCE:
        return {}, 0
    meta: dict[str, str] = {}
    for index in range(first + 1, len(lines)):
        line = lines[index].strip()
        if line == _FENCE:
            return meta, index + 1
        if not line:
            continue
        match = _META.match(line)
        if match is None or match.group(1) not in _META_KEYS:
            raise ScriptError(
                index + 1,
                "the header between --- lines takes only 'title:' and 'author:'",
            )
        meta[match.group(1)] = match.group(2).strip()
    raise ScriptError(first + 1, "the header opened with --- is never closed")


def _paragraph(draft: _Draft) -> Paragraph:
    """One gathered paragraph, its tag read."""
    raw = " ".join(line.strip() for line in draft.lines).strip()
    if raw.startswith("\\"):
        return Paragraph(raw[1:])
    if not raw.startswith("@"):
        return Paragraph(raw)
    match = _TAG.match(raw)
    if match is None:
        raise ScriptError(
            draft.line,
            "a paragraph starting with @ needs '@name:' or '@name(note):' "
            "(write \\@ for a literal @)",
        )
    name, note, text = match.group(1).lower(), match.group(2), match.group(3)
    if SPEAKER_PATTERN.fullmatch(name) is None:  # pragma: no cover - _TAG is stricter
        raise ScriptError(draft.line, f"'{name}' is not a speaker name")
    if not text.strip():
        raise ScriptError(draft.line, f"@{name} has nothing to say")
    cleaned = note.strip() if note is not None else ""
    return Paragraph(text.strip(), name, cleaned or None)


def parse(text: str) -> Book:
    """Read a script. Raises :class:`ScriptError` with the line at fault."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta, start = _front_matter(lines)

    chapters: list[tuple[str, list[Paragraph]]] = [("", [])]
    draft: _Draft | None = None

    def flush() -> None:
        nonlocal draft
        if draft is not None:
            chapters[-1][1].append(_paragraph(draft))
            draft = None

    for index in range(start, len(lines)):
        line = lines[index]
        if not line.strip():
            flush()
            continue
        heading = _HEADING.match(line.strip())
        if heading is not None:
            flush()
            chapters.append(((heading.group(1) or "").strip(), []))
            continue
        if draft is None:
            draft = _Draft(index + 1, [])
        draft.lines.append(line)
    flush()

    return make_book(meta.get("title", ""), meta.get("author", ""), chapters)


def _escaped(text: str) -> str:
    return f"\\{text}" if text.startswith(_SPECIAL) else text


def _line(paragraph: Paragraph) -> str:
    if paragraph.speaker == NARRATOR and paragraph.note is None:
        return _escaped(paragraph.text)
    note = f"({paragraph.note})" if paragraph.note else ""
    return f"@{paragraph.speaker}{note}: {paragraph.text}"


def render(book: Book) -> str:
    """The canonical script for ``book``."""
    out = [_FENCE, f"title: {book.title}"]
    if book.author:
        out.append(f"author: {book.author}")
    out.append(_FENCE)
    for position, chapter in enumerate(book.chapters):
        if position or chapter.title:
            out += ["", f"# {chapter.title}".rstrip()]
        for paragraph in chapter.paragraphs:
            out += ["", _line(paragraph)]
    return "\n".join(out) + "\n"
