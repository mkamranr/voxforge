"""Subtitle line wrapping and compliance, per the Netflix-style rules in §3.

Two separate jobs that are easy to confuse:

``wrap_lines`` decides where a line breaks. ``lint`` decides whether a segment
is compliant. They are kept apart because wrapping happens once, at
segmentation, while linting happens twice -- once then, and again after
translation, since a segment can be compliant in its source language and
non-compliant once translated.

Neither ever shortens text. A violation the user can see and fix is better
than a truncation they cannot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "SubtitleRules",
    "TimedText",
    "Violation",
    "ViolationCode",
    "lint",
    "wrap_lines",
]

_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class SubtitleRules:
    """The constraints a segment is held to.

    Defaults are Netflix's adult-content figures. Children's content uses a
    lower reading rate, which is why this is a value rather than a constant.
    """

    max_chars_per_line: int = 42
    max_lines: int = 2
    max_chars_per_second: float = 17.0
    #: Netflix's minimum is five sixths of a second.
    min_duration_s: float = 5 / 6
    max_duration_s: float = 7.0


@dataclass(frozen=True, slots=True)
class TimedText:
    """Text with a place in the source timeline."""

    text: str
    start_s: float
    end_s: float

    def __post_init__(self) -> None:
        """Reject a segment whose span runs backwards."""
        if self.end_s < self.start_s:
            raise ValueError(
                f"end {self.end_s} is before start {self.start_s}",
            )

    @property
    def duration_s(self) -> float:
        """How long this segment is on screen."""
        return self.end_s - self.start_s

    @property
    def lines(self) -> list[str]:
        """The text as it will be displayed."""
        return self.text.split("\n")

    @property
    def characters(self) -> int:
        """Characters a reader has to get through.

        A line break stands in for the space it replaced, so wrapping a
        segment does not change its reading rate.
        """
        return len(self.text.replace("\n", " "))

    @property
    def chars_per_second(self) -> float:
        """Reading rate. Infinite for a zero-length segment, which lint flags."""
        if self.duration_s <= 0:
            return float("inf")
        return self.characters / self.duration_s


class ViolationCode(StrEnum):
    """What is wrong with a segment."""

    LINE_TOO_LONG = "line_too_long"
    TOO_MANY_LINES = "too_many_lines"
    READING_RATE = "reading_rate"
    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"


@dataclass(frozen=True, slots=True)
class Violation:
    """One broken rule, with the measurement that broke it."""

    code: ViolationCode
    detail: str


def _normalise(text: str) -> str:
    """Collapse all whitespace, including existing line breaks, to single spaces."""
    return _WHITESPACE.sub(" ", text).strip()


def _fill(words: list[str], width: int) -> list[str]:
    """Greedily pack ``words`` into lines of at most ``width`` characters.

    A word longer than ``width`` gets a line to itself and overflows it, which
    is the only alternative to breaking inside a word.
    """
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current = f"{current} {word}"
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def wrap_lines(text: str, rules: SubtitleRules) -> list[str]:
    """Break ``text`` into display lines.

    Uses the fewest lines the width allows, then makes those lines as even as
    possible: a 39/9 split is legal and reads badly, and the balanced 25/23 of
    the same sentence does not.

    The result may exceed ``rules.max_lines``, and a word longer than
    ``max_chars_per_line`` is returned intact on its own line. Both are
    ``lint``'s business to report -- silently dropping text to satisfy a rule
    would be the worse failure.
    """
    words = _normalise(text).split()
    if not words:
        return []

    longest_word = max(len(word) for word in words)
    # A word wider than the limit cannot be honoured; widen to it so the
    # search below has a feasible starting point.
    widest = max(rules.max_chars_per_line, longest_word)
    fewest_lines = len(_fill(words, widest))

    # The narrowest width still needing only `fewest_lines` lines is the
    # balanced one. Monotone in width, so binary search is exact.
    low, high = longest_word, widest
    while low < high:
        middle = (low + high) // 2
        if len(_fill(words, middle)) <= fewest_lines:
            high = middle
        else:
            low = middle + 1
    return _fill(words, low)


def lint(segment: TimedText, rules: SubtitleRules) -> list[Violation]:
    """Every rule ``segment`` breaks, not merely the first.

    A lint panel that reveals one problem per render costs the user a round
    trip for each, so this reports them all.
    """
    violations: list[Violation] = []

    for index, line in enumerate(segment.lines):
        if len(line) > rules.max_chars_per_line:
            violations.append(
                Violation(
                    ViolationCode.LINE_TOO_LONG,
                    f"line {index + 1} is {len(line)} characters, "
                    f"limit {rules.max_chars_per_line}",
                )
            )

    if len(segment.lines) > rules.max_lines:
        violations.append(
            Violation(
                ViolationCode.TOO_MANY_LINES,
                f"{len(segment.lines)} lines, limit {rules.max_lines}",
            )
        )

    rate = segment.chars_per_second
    if rate > rules.max_chars_per_second:
        violations.append(
            Violation(
                ViolationCode.READING_RATE,
                f"{rate:.1f} characters per second, "
                f"limit {rules.max_chars_per_second:.0f}",
            )
        )

    if segment.duration_s < rules.min_duration_s:
        violations.append(
            Violation(
                ViolationCode.TOO_SHORT,
                f"{segment.duration_s:.2f}s on screen, "
                f"minimum {rules.min_duration_s:.2f}s",
            )
        )

    if segment.duration_s > rules.max_duration_s:
        violations.append(
            Violation(
                ViolationCode.TOO_LONG,
                f"{segment.duration_s:.2f}s on screen, "
                f"maximum {rules.max_duration_s:.2f}s",
            )
        )

    return violations
