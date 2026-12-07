"""PDF with a text layer, read with ``pypdf`` (ADR-026).

A PDF has no paragraphs, only positioned lines, so three repairs make its
text readable aloud:

- **running headers, footers and page numbers** go: a line at the top or
  bottom of most pages, digits aside, is furniture, not the book;
- **hyphens at line ends** are joined when the next line starts lower-case;
- **paragraphs** end at a blank line, or where a line ends a sentence and is
  noticeably shorter than the page's usual line.

Chapters come from the outline (bookmarks) when there is one, else the book
is one chapter. **A PDF with no text layer is refused**: it is pictures of
pages, and VoxForge does not do OCR.
"""

from __future__ import annotations

import io
import re
from statistics import median

from voxforge_core.longform.book import Paragraph, make_book, normalise_text
from voxforge_core.longform.importers import Imported, ImportRefused

__all__ = ["read_pdf"]

_MAX_PAGES = 5000
#: Fewer visible characters than this in the whole file means a scan.
_MIN_TEXT_CHARS = 20
_EDGE_LINES = 2
#: Characters a sentence can end on, closing quotes included.
_SENTENCE_END = tuple('.!?:")»…\u201d\u2019')
_PAGE_NUMBER = re.compile(r"^(?:page\s+)?\d+(?:\s+(?:of|/)\s+\d+)?$", re.IGNORECASE)
_DIGITS = re.compile(r"\d+")


def _key(line: str) -> str:
    return _DIGITS.sub("#", line).casefold()


def _furniture(pages: list[list[str]]) -> set[str]:
    """Lines repeated at the edges of most pages: headers and footers."""
    if len(pages) < 4:
        return set()
    counts: dict[str, int] = {}
    for lines in pages:
        edges = {_key(line) for line in lines[:_EDGE_LINES] + lines[-_EDGE_LINES:]}
        for key in edges:
            counts[key] = counts.get(key, 0) + 1
    floor = max(3, len(pages) // 2)
    return {key for key, count in counts.items() if count >= floor}


def _clean(lines: list[str], furniture: set[str]) -> list[str]:
    """``lines`` without page numbers, headers and footers at its edges."""
    last = len(lines) - 1

    def at_edge(index: int) -> bool:
        return index < _EDGE_LINES or index > last - _EDGE_LINES

    return [
        line
        for index, line in enumerate(lines)
        if not (
            at_edge(index)
            and (_key(line) in furniture or _PAGE_NUMBER.fullmatch(line.strip()))
        )
    ]


def _paragraphs(lines: list[str], typical: float) -> list[str]:
    """Lines joined into paragraphs, hyphenation repaired."""
    paragraphs: list[str] = []
    current = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            if current:
                paragraphs.append(current)
            current = ""
            continue
        if current.endswith("-") and current[-2:-1].isalpha() and line[:1].islower():
            current = current[:-1] + line
        else:
            current = f"{current} {line}".strip()
        if line.endswith(_SENTENCE_END) and len(line) < 0.8 * typical:
            paragraphs.append(current)
            current = ""
    if current:
        paragraphs.append(current)
    return paragraphs


def _outline(reader: object) -> list[tuple[int, str]]:
    """Top-level bookmarks as (first page, title), in page order."""
    found: list[tuple[int, str]] = []
    try:
        for item in reader.outline:  # type: ignore[attr-defined]
            if isinstance(item, list):
                continue  # children of the entry before
            page = reader.get_destination_page_number(item)  # type: ignore[attr-defined]
            title = normalise_text(str(getattr(item, "title", "") or ""))
            if page is not None and page >= 0:
                found.append((page, title))
    except Exception:  # a broken outline is not a broken book
        return []
    found.sort(key=lambda entry: entry[0])
    starts: list[tuple[int, str]] = []
    for page, title in found:
        if not starts or page > starts[-1][0]:
            starts.append((page, title))
    return starts


def _meta(reader: object, field: str) -> str:
    try:
        value = getattr(reader.metadata, field, None)  # type: ignore[attr-defined]
    except Exception:  # metadata is optional
        return ""
    return normalise_text(str(value)) if value else ""


def read_pdf(data: bytes, name: str) -> Imported:
    """Import a PDF's bytes. ``name`` is used in messages and as a title."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ImportRefused(f"{name} is password-protected")
        if len(reader.pages) > _MAX_PAGES:
            raise ImportRefused(f"{name} has over {_MAX_PAGES} pages")
        texts = [page.extract_text() or "" for page in reader.pages]
    except ImportRefused:
        raise
    except Exception as error:  # untrusted input: any failure
        raise ImportRefused(f"{name} cannot be read as a PDF ({error})") from None

    if sum(len(re.sub(r"\s", "", text)) for text in texts) < _MIN_TEXT_CHARS:
        raise ImportRefused(
            f"{name} has no text layer: it is scanned images of pages, and "
            "VoxForge does not read text from images (no OCR)"
        )

    pages = [[line for line in text.splitlines() if line.strip()] for text in texts]
    furniture = _furniture(pages)
    cleaned = [_clean(lines, furniture) for lines in pages]
    lengths = [len(line.strip()) for lines in cleaned for line in lines]
    typical = median(lengths) if lengths else 60.0

    starts = _outline(reader) or [(0, "")]
    if starts[0][0] > 0:
        starts.insert(0, (0, ""))
    chapters: list[tuple[str, list[Paragraph]]] = []
    for position, (first, title) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(cleaned)
        lines = [line for page in cleaned[first:end] for line in page]
        if lines and title and normalise_text(lines[0]).casefold() == title.casefold():
            lines = lines[1:]
        chapters.append(
            (title, [Paragraph(text) for text in _paragraphs(lines, typical)])
        )

    book = make_book(_meta(reader, "title") or name, _meta(reader, "author"), chapters)
    empty = sum(1 for text in texts if not text.strip())
    notes = [f"{empty} page(s) had no text and were skipped"] if empty else []
    if len(starts) == 1:
        notes.append(
            "the PDF has no outline, so it is one chapter: split it in the script"
        )
    return Imported(book, "pdf", notes=notes)
