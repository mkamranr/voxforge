"""Reading a file into a :class:`~voxforge_core.longform.book.Book` (ADR-026).

One function per format, all returning :class:`Imported`. Importers are pure:
they read bytes and return text, with no synthesis and no database, so an
import is quick enough to happen inside an API request.

A file that cannot be read honestly is refused with :class:`ImportRefused`
and the reason: a scanned PDF, a DRM-protected EPUB, a corrupt archive. Each
is a message for the user, not a stack trace.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from voxforge_core.longform.book import Book

__all__ = [
    "FORMATS",
    "MAX_IMPORT_BYTES",
    "ImportRefused",
    "Imported",
    "import_book",
    "import_bytes",
]

#: A 300-page novel is a few megabytes; illustrated EPUBs reach tens.
MAX_IMPORT_BYTES = 200 * 1024 * 1024


class ImportRefused(ValueError):
    """The file cannot be imported, for the reason given."""


@dataclass(frozen=True, slots=True)
class Imported:
    """What an import found."""

    book: Book
    #: ``epub``, ``pdf``, ``markdown`` or ``script``.
    kind: str
    cover: bytes | None = None
    #: ``.jpg`` or ``.png``, when there is a cover.
    cover_suffix: str | None = None
    #: What was skipped or guessed, for the user to check.
    notes: list[str] = field(default_factory=list)


def _script(data: bytes, name: str) -> Imported:
    from voxforge_core.longform.script import ScriptError, parse

    try:
        book = parse(_decode(data))
    except ScriptError as error:
        raise ImportRefused(f"{name}: {error}") from None
    if book.title == "Untitled":
        book = replace(book, title=Path(name).stem)
    return Imported(book, "script")


def _decode(data: bytes) -> str:
    """UTF-8 (with or without a BOM), else Latin-1, which never fails."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _markdown(data: bytes, name: str) -> Imported:
    from voxforge_core.longform.importers.markdown import read_markdown

    return read_markdown(_decode(data), Path(name).stem)


def _epub(data: bytes, name: str) -> Imported:
    from voxforge_core.longform.importers.epub import read_epub

    return read_epub(data, Path(name).stem)


def _pdf(data: bytes, name: str) -> Imported:
    from voxforge_core.longform.importers.pdf import read_pdf

    return read_pdf(data, Path(name).stem)


#: Lower-case suffix → reader. Lazy imports, so the PDF library is only
#: loaded for a PDF.
FORMATS = {
    ".epub": _epub,
    ".pdf": _pdf,
    ".md": _markdown,
    ".markdown": _markdown,
    ".txt": _script,
    ".voxscript": _script,
}


def import_bytes(data: bytes, name: str) -> Imported:
    """Import ``data``, a file called ``name``; the suffix picks the format."""
    suffix = Path(name).suffix.lower()
    reader = FORMATS.get(suffix)
    if reader is None:
        known = ", ".join(sorted(FORMATS))
        raise ImportRefused(f"{name}: VoxForge imports {known}, not '{suffix or name}'")
    if len(data) > MAX_IMPORT_BYTES:
        raise ImportRefused(f"{name} is over {MAX_IMPORT_BYTES // 2**20} MB")
    imported = reader(data, name)
    if imported.book.paragraph_count == 0:
        raise ImportRefused(f"{name} has no text to read")
    return imported


def import_book(path: Path) -> Imported:
    """Import the file at ``path``."""
    if not path.is_file():
        raise ImportRefused(f"{path} is not a file")
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ImportRefused(f"{path.name} is over {MAX_IMPORT_BYTES // 2**20} MB")
    return import_bytes(path.read_bytes(), path.name)
