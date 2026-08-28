"""From an ASR result to timed words.

The engine returns segments; :func:`segment_words` wants words. This is the
join between them, and it is deliberately forgiving: a transcript is an hour of
someone's work, and discarding it because one word carried a malformed
timestamp would be the wrong trade every time.

Anything unusable is dropped and the rest is kept. The one thing never done is
inventing a timing -- a word placed at a guessed moment produces a subtitle
that is confidently in the wrong place, which is worse than a missing one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from voxforge_core.dubbing.segmentation import Word

__all__ = ["words_from_segments"]


def _number(value: Any) -> float | None:
    """``value`` as a float, or ``None`` if it is not one.

    ASR output arrives as JSON from a subprocess, so a string where a number
    belongs is a transport bug rather than an impossibility.
    """
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _word(entry: Mapping[str, Any]) -> Word | None:
    """One timed word, or ``None`` if this entry cannot supply one."""
    text = str(entry.get("text", "")).strip()
    if not text:
        return None

    start = _number(entry.get("start"))
    end = _number(entry.get("end"))
    if start is None or end is None or end < start:
        return None

    return Word(text=text, start_s=start, end_s=end)


def _fallback(segment: Mapping[str, Any]) -> Word | None:
    """The whole segment as a single word.

    Used when per-word timings are absent, which happens whenever
    ``word_timestamps`` was off. Segmentation then works at segment
    granularity: coarser than ideal, and far better than nothing.
    """
    return _word(segment)


def words_from_segments(segments: Sequence[Mapping[str, Any]]) -> list[Word]:
    """Flatten ``segments`` into the timed words the segmenter consumes."""
    words: list[Word] = []
    for segment in segments:
        raw = segment.get("words")
        entries = raw if isinstance(raw, list) else []

        timed = [word for word in (_word(entry) for entry in entries) if word]
        if timed:
            words.extend(timed)
            continue

        coarse = _fallback(segment)
        if coarse is not None:
            words.append(coarse)

    return words
