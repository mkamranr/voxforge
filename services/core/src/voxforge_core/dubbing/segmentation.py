"""Turning word timings into subtitle segments.

The ASR engine returns words with timestamps; subtitles need groups of words
with timestamps. Where the groups end is this module's only decision, and it
makes it in a fixed order of preference:

1. **A sentence always ends a segment.** A subtitle spanning a full stop reads
   as one thought when it is two.
2. **When the budget forces a break, take the latest clause boundary** that
   still fits, so the break lands on a comma rather than between an adjective
   and its noun.
3. **Otherwise break at the last word that fits.** A run-on has to end
   somewhere, and somewhere beats nowhere.

What this cannot do is fix the reading rate. Splitting dense speech yields two
dense segments; the characters and the seconds both halve. Rate compliance is
therefore reported by ``lint`` rather than promised here, and a function that
kept splitting to chase it would not converge.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from voxforge_core.audio.segmentation import ends_with_abbreviation
from voxforge_core.dubbing.subtitles import SubtitleRules, TimedText

__all__ = ["Word", "segment_words", "segment_words_by_speaker"]

#: Terminators that end a sentence, subject to the abbreviation check.
_SENTENCE_END = (".", "!", "?", "…")

#: Punctuation that ends a clause -- a second-choice break point.
_CLAUSE_END = (",", ";", ":", "—")

#: Trailing characters that sit outside the punctuation: closing quotes and
#: brackets. `He said "stop."` ends a sentence despite the final quote mark.
#: The curly quotes are deliberate: ASR output contains them, and stripping
#: only the ASCII ones would miss every typographic transcript.
_TRAILING = "\"')]}»”’"  # noqa: RUF001


@dataclass(frozen=True, slots=True)
class Word:
    """One word, as the ASR engine timed it."""

    text: str
    start_s: float
    end_s: float
    #: Who said it, once diarization has run (M8). ``None`` before that, and
    #: then segmentation ignores speakers entirely.
    speaker: str | None = None


def _bare(text: str) -> str:
    """``text`` without trailing quotes or brackets."""
    return text.rstrip(_TRAILING)


def _ends_sentence(text: str) -> bool:
    """Whether this word closes a sentence rather than an abbreviation."""
    stripped = _bare(text)
    if not stripped.endswith(_SENTENCE_END):
        return False
    # Reuses M3's list so "9 a.m. tomorrow" stays one segment, and so adding an
    # abbreviation fixes segmentation and transcript cleanup at once.
    return not ends_with_abbreviation(stripped)


def _ends_clause(text: str) -> bool:
    """Whether this word closes a clause."""
    return _bare(text).endswith(_CLAUSE_END)


def _text_of(group: Sequence[Word]) -> str:
    return " ".join(word.text for word in group)


def _fits(group: Sequence[Word], max_chars: int, max_duration_s: float) -> bool:
    """Whether ``group`` is a legal segment on shape alone."""
    if not group:
        return True
    span = group[-1].end_s - group[0].start_s
    return len(_text_of(group)) <= max_chars and span <= max_duration_s


def _sentences(words: Sequence[Word]) -> list[list[Word]]:
    """Split at every sentence end and every change of speaker.

    Both before any budget is considered. A speaker change is a harder break
    than a sentence end: one subtitle event never holds two people's words,
    because it is spoken by one voice.
    """
    groups: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        if current and word.speaker != current[-1].speaker:
            groups.append(current)
            current = []
        current.append(word)
        if _ends_sentence(word.text):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _cut(group: Sequence[Word], max_chars: int, max_duration_s: float) -> int:
    """Index of the last word of the first segment of ``group``.

    Walks forward while the prefix still fits, remembering the latest clause
    boundary seen. The clause boundary wins if there was one; otherwise the
    longest prefix that fits does.
    """
    last_fitting = 0
    last_clause: int | None = None
    for index in range(len(group) - 1):
        if not _fits(group[: index + 1], max_chars, max_duration_s):
            break
        last_fitting = index
        if _ends_clause(group[index].text):
            last_clause = index
    return last_clause if last_clause is not None else last_fitting


def segment_words(words: Sequence[Word], rules: SubtitleRules) -> list[TimedText]:
    """Group ``words`` into segments obeying ``rules``' shape constraints.

    Timings come from the words themselves, so segments never overlap and
    never claim time the speaker was not talking.
    """
    return [text for text, _ in segment_words_by_speaker(words, rules)]


def segment_words_by_speaker(
    words: Sequence[Word], rules: SubtitleRules
) -> list[tuple[TimedText, str | None]]:
    """:func:`segment_words`, with the speaker of each segment beside it.

    Every word of a segment has that speaker, since :func:`_sentences` breaks
    at each change before any budget is applied.
    """
    max_chars = rules.max_chars_per_line * rules.max_lines
    segments: list[tuple[TimedText, str | None]] = []

    def emit(group: Sequence[Word]) -> None:
        text = TimedText(
            text=_text_of(group), start_s=group[0].start_s, end_s=group[-1].end_s
        )
        segments.append((text, group[0].speaker))

    for sentence in _sentences(words):
        remaining: Sequence[Word] = sentence
        while remaining:
            if _fits(remaining, max_chars, rules.max_duration_s):
                emit(remaining)
                break
            cut = _cut(remaining, max_chars, rules.max_duration_s)
            emit(remaining[: cut + 1])
            remaining = remaining[cut + 1 :]

    return segments
