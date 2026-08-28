"""Grouping word timings into subtitle segments.

What this can and cannot guarantee is the point. It controls where breaks go,
so it can always satisfy the character and duration limits. It does not control
how fast the speaker talks, so a dense passage yields a compliant *shape* at a
non-compliant reading rate -- and that is `lint`'s to report, not this
function's to hide by splitting further, which would not help.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from voxforge_core.dubbing.segmentation import Word, segment_words
from voxforge_core.dubbing.subtitles import SubtitleRules

RULES = SubtitleRules()


def _speech(text: str, start: float = 0.0, per_word: float = 0.4) -> list[Word]:
    """Evenly paced words, for tests about grouping rather than timing."""
    words = []
    at = start
    for token in text.split():
        words.append(Word(token, at, at + per_word))
        at += per_word
    return words


def _texts(words: list[Word], rules: SubtitleRules = RULES) -> list[str]:
    return [segment.text for segment in segment_words(words, rules)]


class TestGrouping:
    def test_a_short_utterance_is_one_segment(self) -> None:
        assert _texts(_speech("Hello there.")) == ["Hello there."]

    def test_returns_nothing_for_no_words(self) -> None:
        assert segment_words([], RULES) == []

    def test_never_splits_inside_a_word(self) -> None:
        segments = segment_words(_speech("antidisestablishmentarianism " * 6), RULES)
        for segment in segments:
            for spoken in segment.text.split():
                assert spoken == "antidisestablishmentarianism"

    def test_splits_when_the_character_budget_is_exceeded(self) -> None:
        # Two lines of 42 is 84 characters; this is comfortably past it.
        segments = _texts(_speech("word " * 40))
        assert len(segments) > 1
        for text in segments:
            assert len(text) <= RULES.max_chars_per_line * RULES.max_lines


class TestBoundaries:
    def test_prefers_to_break_after_a_sentence(self) -> None:
        """A break mid-clause reads worse than one at a full stop."""
        words = _speech("The first sentence ends here. The second one starts now.")
        assert _texts(words) == [
            "The first sentence ends here.",
            "The second one starts now.",
        ]

    def test_falls_back_to_a_clause_boundary(self) -> None:
        """Only when the budget forces a break at all.

        Text that fits stays whole -- breaking a comma that did not need
        breaking would be worse than the run-on it avoided.
        """
        words = _speech(
            "This clause runs on for quite a long while indeed, "
            "and then another one follows it here as well",
            per_word=0.3,
        )
        segments = _texts(words)
        assert len(segments) == 2
        assert segments[0].endswith(",")

    def test_text_that_fits_is_not_broken_at_a_comma(self) -> None:
        assert _texts(_speech("Short, and sweet")) == ["Short, and sweet"]

    def test_breaks_anywhere_when_there_is_no_punctuation(self) -> None:
        """A run-on still has to be split. Somewhere beats nowhere."""
        segments = _texts(_speech("alpha " * 30))
        assert len(segments) > 1


class TestDuration:
    def test_respects_the_maximum_on_screen_time(self) -> None:
        # Slow speech: few characters, but far too long for one segment.
        words = _speech("one two three four five six", per_word=2.0)
        for segment in segment_words(words, RULES):
            assert segment.duration_s <= RULES.max_duration_s

    def test_timings_come_from_the_words(self) -> None:
        words = _speech("Hello there.", start=5.0, per_word=0.5)
        segment = segment_words(words, RULES)[0]
        assert segment.start_s == pytest.approx(5.0)
        assert segment.end_s == pytest.approx(6.0)

    def test_segments_do_not_overlap(self) -> None:
        segments = segment_words(_speech("word " * 40), RULES)
        for earlier, later in pairwise(segments):
            assert earlier.end_s <= later.start_s


class TestWhatItDoesNotPromise:
    def test_fast_speech_still_produces_a_high_reading_rate(self) -> None:
        """Splitting cannot fix a fast talker.

        Two halves of dense speech are two dense segments. Segmentation gets
        the shape right and lint reports the rate; pretending otherwise would
        mean splitting forever and never converging.
        """
        words = _speech("word " * 20, per_word=0.05)
        segments = segment_words(words, RULES)
        assert any(s.chars_per_second > RULES.max_chars_per_second for s in segments)

    def test_but_the_shape_is_always_compliant(self) -> None:
        words = _speech("word " * 20, per_word=0.05)
        for segment in segment_words(words, RULES):
            assert len(segment.text) <= RULES.max_chars_per_line * RULES.max_lines
            assert segment.duration_s <= RULES.max_duration_s


class TestConfiguration:
    def test_tighter_rules_produce_more_segments(self) -> None:
        words = _speech("word " * 30)
        loose = segment_words(words, RULES)
        tight = segment_words(words, SubtitleRules(max_chars_per_line=20))
        assert len(tight) > len(loose)
