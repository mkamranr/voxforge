"""Markdown, read for its text (ADR-026).

Headings start chapters. Which level is the chapter level: the highest level
the file uses, unless that level appears once, first, as the document's
title, in which case chapters are the level below and the single heading is
the book's title. Deeper headings are read as paragraphs.

Emphasis, links and inline code become their text, images are dropped, and
fenced or indented code blocks are skipped and counted, because a listener
cannot use code read aloud. A YAML front matter block may give ``title`` and
``author``.
"""

from __future__ import annotations

import re

from voxforge_core.longform.book import Paragraph, make_book
from voxforge_core.longform.importers import Imported

__all__ = ["read_markdown", "strip_inline"]

_ATX = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_RULE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_META = re.compile(r"^(title|author)\s*:\s*(.*)$", re.IGNORECASE)

_INLINE = (
    (re.compile(r"!\[[^\]]*\]\([^)]*\)"), ""),  # images
    (re.compile(r"\[([^\]]*)\]\([^)]*\)"), r"\1"),  # links
    (re.compile(r"\[([^\]]*)\]\[[^\]]*\]"), r"\1"),  # reference links
    (re.compile(r"<[^>]+>"), ""),  # inline HTML
    (re.compile(r"`([^`]*)`"), r"\1"),  # inline code
    (re.compile(r"(\*\*|__)(.+?)\1"), r"\2"),  # strong
    (re.compile(r"(?<![\w*])[*_](?!\s)(.+?)(?<!\s)[*_](?![\w*])"), r"\1"),  # emphasis
    (re.compile(r"~~(.+?)~~"), r"\1"),  # strikethrough
)


_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!~<>|])")
#: Escaped characters are parked in the private-use area while the inline
#: patterns run, so ``\\*literal\\*`` is never read as emphasis.
_PARK = 0xE000


def strip_inline(text: str) -> str:
    """``text`` with inline Markdown reduced to what would be read."""
    text = _ESCAPE.sub(lambda m: chr(_PARK + ord(m.group(1))), text)
    for pattern, replacement in _INLINE:
        text = pattern.sub(replacement, text)
    return "".join(
        chr(ord(c) - _PARK) if _PARK <= ord(c) < _PARK + 128 else c for c in text
    )


def _front_matter(lines: list[str]) -> tuple[dict[str, str], list[str]]:
    if not lines or lines[0].strip() != "---":
        return {}, lines
    for index in range(1, len(lines)):
        if lines[index].strip() in {"---", "..."}:
            meta = {
                m.group(1).lower(): m.group(2).strip().strip("\"'")
                for line in lines[1:index]
                if (m := _META.match(line.strip()))
            }
            return meta, lines[index + 1 :]
    return {}, lines


def _chapter_level(lines: list[str]) -> tuple[int, str | None]:
    """The chapter heading level, and the title heading if there is one."""
    headings = [
        (len(m.group(1)), m.group(2)) for line in lines if (m := _ATX.match(line))
    ]
    if not headings:
        return 0, None
    top = min(level for level, _ in headings)
    at_top = [text for level, text in headings if level == top]
    deeper = any(level > top for level, _ in headings)
    if len(at_top) == 1 and headings[0][0] == top and deeper:
        return min(level for level, _ in headings if level > top), at_top[0]
    return top, None


def read_markdown(text: str, name: str) -> Imported:
    """Import Markdown source. ``name`` is the title if the file gives none."""
    meta, lines = _front_matter(text.replace("\r\n", "\n").split("\n"))
    level, title_heading = _chapter_level(lines)

    chapters: list[tuple[str, list[Paragraph]]] = [("", [])]
    gathered: list[str] = []
    code_blocks = 0
    in_fence = False
    in_indent = False

    def flush() -> None:
        if gathered:
            chapters[-1][1].append(Paragraph(strip_inline(" ".join(gathered))))
            gathered.clear()

    for line in lines:
        if _FENCE.match(line):
            flush()
            in_fence = not in_fence
            code_blocks += in_fence
            continue
        if in_fence:
            continue
        heading = _ATX.match(line)
        if heading is not None:
            flush()
            depth, words = len(heading.group(1)), strip_inline(heading.group(2))
            if (
                title_heading is not None
                and heading.group(2) == title_heading
                and depth < level
            ):
                continue
            if depth == level:
                chapters.append((words, []))
            else:
                chapters[-1][1].append(Paragraph(words))
            continue
        if not line.strip() or _RULE.match(line):
            flush()
            continue
        if line.startswith(("    ", "\t")) and not gathered:
            # Indented code: a run of such lines is one block.
            code_blocks += not in_indent
            in_indent = True
            continue
        in_indent = False
        if _LIST.match(line):
            flush()
            line = _LIST.sub("", line, count=1)
        gathered.append(line.lstrip("> ").strip())
    flush()

    title = meta.get("title") or (
        strip_inline(title_heading) if title_heading else name
    )
    book = make_book(title, meta.get("author", ""), chapters)
    notes = [f"skipped {code_blocks} code block(s)"] if code_blocks else []
    return Imported(book, "markdown", notes=notes)
