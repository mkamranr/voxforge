"""Splitting text into synthesizable sentences.

Sentence-level streaming (per the M2 plan) means the pipeline does the
splitting, because Piper returns one chunk for a whole utterance. The split
point determines when the first audio arrives, so this is latency work as much
as text work.
"""

from __future__ import annotations

import re

__all__ = ["MAX_SENTENCE_CHARS", "ends_with_abbreviation", "split_sentences"]

#: Longer than this and a "sentence" is really a run-on, which would delay the
#: first chunk past the point of the whole exercise. Split on a clause boundary
#: instead, then anywhere.
MAX_SENTENCE_CHARS = 240

#: Abbreviations whose trailing period does not end a sentence. Not exhaustive
#: and cannot be: this is a heuristic, and the failure mode is a split in an
#: awkward place rather than wrong audio.
_ABBREVIATIONS = frozenset(
    {
        # Titles
        "mr",
        "mrs",
        "ms",
        "mx",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "rev",
        # Times and dates -- common in narration, and "9 a.m. tomorrow" split
        # into two sentences reads with a falling contour on "a.m."
        "a.m",
        "p.m",
        "am",
        "pm",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        # Latin and editorial
        "vs",
        "etc",
        "e.g",
        "i.e",
        "cf",
        "al",
        "ca",
        "approx",
        "no",
        "fig",
        "vol",
        "ch",
        "pp",
        "ed",
        "eds",
        # Organisations
        "inc",
        "ltd",
        "co",
        "corp",
        "dept",
        "univ",
    }
)

#: A terminator followed by whitespace. Closing quotes and brackets are allowed
#: between the two so a quoted sentence splits after the quote, not before it.

# from users and from EPUB imports, both of which use typographic quotes.
_BOUNDARY = re.compile(r'(?<=[.!?])["\'”’)\]]*\s+')  # noqa: RUF001

_TRAILING_WORD = re.compile(r"([\w.]+)[.!?]$", re.UNICODE)

#: Clause boundaries, in the order they are preferred when a sentence must be
#: broken up. A semicolon is a cleaner place to breathe than a comma.
_CLAUSE_MARKS = (";", ":", "—", ",")


def ends_with_abbreviation(text: str) -> bool:
    """Whether ``text`` ends in an abbreviation rather than a sentence.

    Public because transcript cleanup needs the same judgement when deciding
    where to capitalise: "9 a.m. tomorrow" must not become "9 a.m. Tomorrow".
    One list, used by both, so adding an abbreviation fixes both at once.
    """
    match = _TRAILING_WORD.search(text.strip())
    if match is None:
        return False
    word = match.group(1).rstrip(".").lower()
    if word in _ABBREVIATIONS:
        return True
    # A single letter followed by a period is almost always an initial:
    # "J. R. R. Tolkien" should not become four sentences.
    return len(word) == 1 and word.isalpha()


def _split_long(sentence: str, limit: int) -> list[str]:
    """Break an over-long sentence at the best available seam."""
    if len(sentence) <= limit:
        return [sentence]

    for mark in _CLAUSE_MARKS:
        cut = sentence.rfind(mark, 0, limit)
        if cut > limit // 3:
            head = sentence[: cut + 1].strip()
            tail = sentence[cut + 1 :].strip()
            return [head, *_split_long(tail, limit)] if tail else [head]

    # No punctuation to lean on: break at the last space that fits. Splitting
    # mid-word would make the engine mispronounce both halves.
    cut = sentence.rfind(" ", 0, limit)
    if cut <= 0:
        cut = limit
    head = sentence[:cut].strip()
    tail = sentence[cut:].strip()
    return [head, *_split_long(tail, limit)] if tail else [head]


def split_sentences(text: str, *, limit: int = MAX_SENTENCE_CHARS) -> list[str]:
    """Split text into chunks suitable for one synthesis call each.

    Returns an empty list for text with nothing speakable in it, so callers do
    not have to distinguish "no input" from "whitespace".
    """
    normalised = " ".join(text.split())
    if not normalised:
        return []

    pieces = _BOUNDARY.split(normalised)

    # Rejoin pieces that were split at an abbreviation's period rather than at
    # a real sentence end.
    merged: list[str] = []
    for piece in pieces:
        candidate = piece.strip()
        if not candidate:
            continue
        if merged and ends_with_abbreviation(merged[-1]):
            merged[-1] = f"{merged[-1]} {candidate}"
        else:
            merged.append(candidate)

    result: list[str] = []
    for sentence in merged:
        result.extend(part for part in _split_long(sentence, limit) if part)
    return result
