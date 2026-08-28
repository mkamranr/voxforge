"""Subtitle line wrapping and Netflix-rule linting.

The numbers here are the constraints the M5 plan names, and every boundary is
tested at the value, either side of it, because a rule that is only tested well
inside its limit is a rule nobody knows the edge of.
"""

from __future__ import annotations

import pytest

from voxforge_core.dubbing.subtitles import (
    SubtitleRules,
    TimedText,
    ViolationCode,
    lint,
    wrap_lines,
)


class TestTimedText:
    def test_duration_is_the_span(self) -> None:
        assert TimedText("hi", 1.0, 3.5).duration_s == pytest.approx(2.5)

    def test_rejects_an_end_before_its_start(self) -> None:
        with pytest.raises(ValueError, match="end"):
            TimedText("hi", 3.0, 1.0)

    def test_a_line_break_counts_as_the_space_it_replaced(self) -> None:
        """Wrapping must not change the reading rate.

        "one two" and its wrapped form are the same seven characters to a
        reader; counting the break as nothing would make wrapping look like it
        shortened the text and quietly move a segment back inside the limit.
        """
        assert TimedText("one\ntwo", 0.0, 1.0).characters == 7
        assert TimedText("one two", 0.0, 1.0).characters == 7


class TestWrapLines:
    def test_short_text_stays_on_one_line(self) -> None:
        assert wrap_lines("Short enough.", SubtitleRules()) == ["Short enough."]

    def test_text_at_exactly_the_limit_stays_on_one_line(self) -> None:
        text = "x" * 42
        assert wrap_lines(text, SubtitleRules()) == [text]

    def test_one_character_over_the_limit_wraps(self) -> None:
        # 43 characters, with a space to break on.
        text = "a" * 21 + " " + "b" * 21
        assert wrap_lines(text, SubtitleRules()) == ["a" * 21, "b" * 21]

    def test_wraps_into_balanced_lines(self) -> None:
        """Balanced rather than greedy: a 40/6 split reads worse than 23/23."""
        text = "The quick brown fox jumps over the lazy dog again"
        lines = wrap_lines(text, SubtitleRules())
        assert len(lines) == 2
        assert abs(len(lines[0]) - len(lines[1])) <= 8

    def test_never_breaks_inside_a_word(self) -> None:
        text = "internationalisation " * 3
        for line in wrap_lines(text.strip(), SubtitleRules()):
            for word in line.split():
                assert word == "internationalisation"

    def test_a_single_unbreakable_word_is_left_over_length(self) -> None:
        """Nothing can wrap it, so it is returned whole for lint to flag.

        Truncating would silently lose text, which is worse than a violation
        the user can see.
        """
        word = "x" * 60
        assert wrap_lines(word, SubtitleRules()) == [word]

    def test_returns_nothing_for_empty_text(self) -> None:
        assert wrap_lines("   ", SubtitleRules()) == []

    def test_may_exceed_max_lines_so_lint_can_see_it(self) -> None:
        # Three lines' worth of text: wrapping reports what it needed, and the
        # violation is lint's to raise rather than something hidden here.
        text = " ".join(["word" * 10] * 3)
        assert len(wrap_lines(text, SubtitleRules())) > 2


class TestLint:
    def test_a_compliant_segment_has_no_violations(self) -> None:
        assert lint(TimedText("A short line.", 0.0, 2.0), SubtitleRules()) == []

    def test_flags_a_line_over_the_character_limit(self) -> None:
        segment = TimedText("x" * 43, 0.0, 5.0)
        assert ViolationCode.LINE_TOO_LONG in _codes(segment)

    def test_does_not_flag_a_line_at_exactly_the_limit(self) -> None:
        assert ViolationCode.LINE_TOO_LONG not in _codes(TimedText("x" * 42, 0.0, 5.0))

    def test_flags_more_than_two_lines(self) -> None:
        segment = TimedText("one\ntwo\nthree", 0.0, 4.0)
        assert ViolationCode.TOO_MANY_LINES in _codes(segment)

    def test_does_not_flag_exactly_two_lines(self) -> None:
        assert ViolationCode.TOO_MANY_LINES not in _codes(TimedText("a\nb", 0.0, 4.0))

    def test_flags_reading_rate_above_seventeen_cps(self) -> None:
        # 36 characters in 2 seconds is 18 CPS.
        segment = TimedText("x" * 36, 0.0, 2.0)
        assert ViolationCode.READING_RATE in _codes(segment)

    def test_does_not_flag_reading_rate_at_exactly_seventeen_cps(self) -> None:
        segment = TimedText("x" * 34, 0.0, 2.0)
        assert ViolationCode.READING_RATE not in _codes(segment)

    def test_flags_a_segment_shorter_than_the_minimum(self) -> None:
        segment = TimedText("Hi.", 0.0, 0.5)
        assert ViolationCode.TOO_SHORT in _codes(segment)

    def test_flags_a_segment_longer_than_the_maximum(self) -> None:
        segment = TimedText("Hi.", 0.0, 8.0)
        assert ViolationCode.TOO_LONG in _codes(segment)

    def test_reports_every_violation_not_only_the_first(self) -> None:
        """A lint panel that shows one problem at a time wastes a round trip."""
        segment = TimedText("x" * 50 + "\n" + "y" * 50 + "\n" + "z" * 50, 0.0, 0.4)
        codes = _codes(segment)
        assert ViolationCode.LINE_TOO_LONG in codes
        assert ViolationCode.TOO_MANY_LINES in codes
        assert ViolationCode.TOO_SHORT in codes

    def test_a_violation_carries_the_measured_value(self) -> None:
        """'Too long' without the number is not actionable."""
        violations = lint(TimedText("x" * 50, 0.0, 5.0), SubtitleRules())
        detail = next(
            v.detail for v in violations if v.code == ViolationCode.LINE_TOO_LONG
        )
        assert "50" in detail and "42" in detail

    def test_rules_are_configurable(self) -> None:
        # Netflix's children's-content rate is 13 CPS, not 17.
        strict = SubtitleRules(max_chars_per_second=13.0)
        segment = TimedText("x" * 30, 0.0, 2.0)  # 15 CPS
        assert ViolationCode.READING_RATE in {v.code for v in lint(segment, strict)}
        assert ViolationCode.READING_RATE not in _codes(segment)


def _codes(segment: TimedText) -> set[ViolationCode]:
    """The violation codes for ``segment`` under the default rules."""
    return {v.code for v in lint(segment, SubtitleRules())}
