"""The text of an XHTML document as paragraphs, as a listener should hear it.

Block elements end a paragraph; inline ones do not. What is not meant to be
read aloud is dropped: scripts and styles, footnote markers and the notes
themselves, and navigation. Images have no text to read, and their ``alt``
is a description for someone who cannot see them, not part of the book.

The standard library's ``html.parser`` reads it, not an XML parser: it
tolerates the malformed markup real EPUBs contain, and it expands no DTD
entities, so a hostile file cannot make it allocate without bound.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser

from voxforge_core.longform.book import normalise_text

__all__ = ["Block", "blocks_of"]

_BLOCKS = frozenset(
    {
        "p", "div", "li", "blockquote", "pre", "td", "th", "dd", "dt",
        "figcaption", "section", "article", "header", "footer", "tr",
        "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr", "body",
    }
)  # fmt: skip
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
#: Dropped with everything inside them.
_SKIPPED = frozenset(
    {"script", "style", "head", "title", "nav", "aside", "sup", "svg", "math"}
)
#: epub:type and role values that mark a footnote or its marker.
_NOTES = frozenset(
    {"noteref", "footnote", "endnote", "rearnote", "footnotes", "endnotes",
     "doc-noteref", "doc-footnote", "doc-endnote", "doc-endnotes", "pagebreak",
     "doc-pagebreak"}
)  # fmt: skip
_VOID = frozenset({"br", "hr", "img", "meta", "link", "input", "area", "col", "wbr"})


@dataclass(frozen=True, slots=True)
class Block:
    """One paragraph of text, and whether it was a heading."""

    text: str
    heading: bool = False


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self._text: list[str] = []
        self._heading = 0
        #: The stack of open elements that drop their content, by tag.
        self._skipping: list[str] = []

    def _flush(self) -> None:
        text = normalise_text("".join(self._text))
        self._text = []
        if text:
            self.blocks.append(Block(text, heading=self._heading > 0))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._skipping:
            if tag not in _VOID:
                self._skipping.append(tag)
            return
        kinds = {
            word
            for name, value in attrs
            if name in {"epub:type", "role"} and value
            for word in value.lower().split()
        }
        if tag in _SKIPPED or kinds & _NOTES:
            if tag not in _VOID:
                self._skipping.append(tag)
            return
        if tag in _BLOCKS:
            self._flush()
        if tag in _HEADINGS:
            self._heading += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._skipping and tag.lower() in _BLOCKS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skipping:
            # Close up to the matching tag; tolerate a missing end tag inside.
            if tag in self._skipping:
                while self._skipping and self._skipping.pop() != tag:
                    pass
            return
        if tag in _BLOCKS:
            self._flush()
        if tag in _HEADINGS and self._heading:
            self._heading -= 1

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self._text.append(data)


def blocks_of(markup: str) -> list[Block]:
    """The paragraphs of ``markup``, in reading order."""
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    reader._flush()
    return reader.blocks
