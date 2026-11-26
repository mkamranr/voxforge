"""Turning an ASR result into the words the segmenter needs.

The engine returns segments, each optionally carrying per-word timings. This is
the adapter between that shape and :func:`segment_words`, and most of it is
about the cases where the timings are missing or malformed -- because a dub
that crashes on one odd segment has lost the whole transcript.
"""

from __future__ import annotations

from typing import Any

from voxforge_core.dubbing.transcript import words_from_segments


def _segment(
    words: list[dict[str, Any]] | None = None, **overrides: Any
) -> dict[str, Any]:
    segment = {"index": 0, "start": 0.0, "end": 2.0, "text": "hello there"}
    if words is not None:
        segment["words"] = words
    return {**segment, **overrides}


class TestWordLevelTimings:
    def test_are_used_when_present(self) -> None:
        words = words_from_segments(
            [
                _segment(
                    [
                        {"text": "hello", "start": 0.0, "end": 0.5},
                        {"text": "there", "start": 0.5, "end": 1.0},
                    ]
                )
            ]
        )
        assert [w.text for w in words] == ["hello", "there"]
        assert words[0].start_s == 0.0
        assert words[1].end_s == 1.0

    def test_leading_spaces_are_stripped(self) -> None:
        """faster-whisper returns words with a leading space.

        Left in, every joined segment gets double spaces and every character
        count is wrong -- which silently shifts the reading rate.
        """
        words = words_from_segments(
            [_segment([{"text": " hello", "start": 0.0, "end": 0.5}])]
        )
        assert words[0].text == "hello"

    def test_words_from_several_segments_are_concatenated(self) -> None:
        words = words_from_segments(
            [
                _segment([{"text": "one", "start": 0.0, "end": 0.5}]),
                _segment([{"text": "two", "start": 1.0, "end": 1.5}], index=1),
            ]
        )
        assert [w.text for w in words] == ["one", "two"]


class TestFallingBack:
    def test_a_segment_with_no_words_becomes_one_word(self) -> None:
        """word_timestamps can be off. A coarse segment beats no segment."""
        words = words_from_segments([_segment()])
        assert len(words) == 1
        assert words[0].text == "hello there"
        assert words[0].start_s == 0.0
        assert words[0].end_s == 2.0

    def test_an_empty_words_list_also_falls_back(self) -> None:
        words = words_from_segments([_segment([])])
        assert [w.text for w in words] == ["hello there"]


class TestBadInput:
    def test_returns_nothing_for_no_segments(self) -> None:
        assert words_from_segments([]) == []

    def test_a_word_with_no_timing_is_skipped(self) -> None:
        words = words_from_segments(
            [
                _segment(
                    [
                        {"text": "keep", "start": 0.0, "end": 0.5},
                        {"text": "drop"},
                    ]
                )
            ]
        )
        assert [w.text for w in words] == ["keep"]

    def test_a_blank_word_is_skipped(self) -> None:
        words = words_from_segments(
            [
                _segment(
                    [
                        {"text": "  ", "start": 0.0, "end": 0.2},
                        {"text": "real", "start": 0.2, "end": 0.5},
                    ]
                )
            ]
        )
        assert [w.text for w in words] == ["real"]

    def test_a_segment_with_no_text_at_all_is_skipped(self) -> None:
        assert words_from_segments([_segment(text="   ")]) == []

    def test_a_word_whose_end_precedes_its_start_is_skipped(self) -> None:
        """Rather than letting TimedText raise later, deep inside segmenting."""
        words = words_from_segments(
            [
                _segment(
                    [
                        {"text": "backwards", "start": 1.0, "end": 0.5},
                        {"text": "forwards", "start": 1.0, "end": 1.5},
                    ]
                )
            ]
        )
        assert [w.text for w in words] == ["forwards"]

    def test_a_non_numeric_timing_is_skipped_not_fatal(self) -> None:
        words = words_from_segments(
            [
                _segment(
                    [
                        {"text": "bad", "start": "soon", "end": 0.5},
                        {"text": "good", "start": 0.5, "end": 1.0},
                    ]
                )
            ]
        )
        assert [w.text for w in words] == ["good"]
