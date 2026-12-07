"""Joining diarization turns to transcript words (ADR-025).

The engine's clusters are arbitrary numbers. What the editor sees is
``speaker-1…N`` by first appearance, every word attributed, and no segment
holding two people's words.
"""

from __future__ import annotations

from voxforge_core.dubbing.segmentation import Word, segment_words_by_speaker
from voxforge_core.dubbing.speakers import (
    Turn,
    assign_speakers,
    label_turns,
    turns_from_payload,
)
from voxforge_core.dubbing.subtitles import SubtitleRules


def _w(start: float, end: float, text: str = "word") -> Word:
    return Word(text, start, end)


def _speakers(words: list[Word], turns: list[Turn]) -> list[str | None]:
    return [w.speaker for w in assign_speakers(words, turns)]


class TestAssignment:
    def test_a_word_inside_a_turn_takes_its_speaker(self) -> None:
        turns = [Turn(0, 5, "speaker-1"), Turn(5, 10, "speaker-2")]
        assert _speakers([_w(1, 2), _w(6, 7)], turns) == ["speaker-1", "speaker-2"]

    def test_a_straddling_word_goes_to_the_larger_overlap(self) -> None:
        turns = [Turn(0, 5, "speaker-1"), Turn(5, 10, "speaker-2")]
        assert _speakers([_w(4.6, 6.0)], turns) == ["speaker-2"]
        assert _speakers([_w(4.4, 5.2)], turns) == ["speaker-1"]

    def test_overlapping_turns_give_the_word_to_the_dominant_one(self) -> None:
        turns = [Turn(0, 10, "speaker-1"), Turn(3, 3.5, "speaker-2")]
        assert _speakers([_w(3.0, 3.6)], turns) == ["speaker-1"]

    def test_a_word_between_turns_takes_the_nearest(self) -> None:
        turns = [Turn(0, 2, "speaker-1"), Turn(8, 10, "speaker-2")]
        assert _speakers([_w(2.5, 3.0), _w(7.0, 7.5)], turns) == [
            "speaker-1",
            "speaker-2",
        ]

    def test_words_before_the_first_and_after_the_last_turn_are_attributed(
        self,
    ) -> None:
        turns = [Turn(5, 6, "speaker-1"), Turn(7, 8, "speaker-2")]
        assert _speakers([_w(0, 1), _w(20, 21)], turns) == ["speaker-1", "speaker-2"]

    def test_a_long_turn_stays_a_candidate_across_many_words(self) -> None:
        turns = [Turn(0, 100, "speaker-1"), Turn(50, 51, "speaker-2")]
        words = [_w(t, t + 0.4) for t in range(0, 100, 5)]
        assert set(_speakers(words, turns)) == {"speaker-1"}

    def test_no_turns_leaves_words_unattributed(self) -> None:
        assert _speakers([_w(0, 1)], []) == [None]

    def test_order_of_inputs_does_not_matter(self) -> None:
        turns = [Turn(5, 10, "speaker-2"), Turn(0, 5, "speaker-1")]
        assert _speakers([_w(1, 2), _w(6, 7)], turns) == ["speaker-1", "speaker-2"]


class TestLabelling:
    def test_labels_follow_first_appearance_not_cluster_number(self) -> None:
        turns = [Turn(0, 3, "7"), Turn(3, 6, "2"), Turn(6, 9, "7")]
        assert [t.speaker for t in label_turns(turns)] == [
            "speaker-1",
            "speaker-2",
            "speaker-1",
        ]

    def test_a_cluster_under_the_floor_is_folded_away(self) -> None:
        turns = [Turn(0, 5, "0"), Turn(5, 5.5, "1"), Turn(5.5, 10, "0")]
        labelled = label_turns(turns)
        assert {t.speaker for t in labelled} == {"speaker-1"}

    def test_speech_is_summed_across_a_clusters_turns(self) -> None:
        turns = [Turn(0, 5, "0"), *(Turn(10 + i, 10.5 + i, "1") for i in range(5))]
        assert {t.speaker for t in label_turns(turns)} == {"speaker-1", "speaker-2"}

    def test_when_every_cluster_is_small_the_largest_survives(self) -> None:
        turns = [Turn(0, 0.5, "0"), Turn(1, 2, "1")]
        assert [(t.start_s, t.speaker) for t in label_turns(turns)] == [
            (1, "speaker-1")
        ]

    def test_folded_speech_is_reattributed_by_assignment(self) -> None:
        turns = label_turns([Turn(0, 5, "0"), Turn(5, 5.5, "1"), Turn(5.5, 10, "0")])
        assert _speakers([_w(5.1, 5.4)], turns) == ["speaker-1"]


class TestPayload:
    def test_reads_the_engine_shape(self) -> None:
        raw = [{"start": 0.0, "end": 1.5, "speaker": 3}]
        assert turns_from_payload(raw) == [Turn(0.0, 1.5, "3")]

    def test_malformed_entries_cost_one_turn_each(self) -> None:
        raw = [
            {"start": 0, "end": 1, "speaker": 0},
            {"start": "x", "end": 1, "speaker": 0},
            {"end": 1, "speaker": 0},
            {"start": 2, "end": 1, "speaker": 0},
            {"start": 3, "end": 4, "speaker": None},
        ]
        assert turns_from_payload(raw) == [Turn(0, 1, "0")]


class TestSegmentation:
    RULES = SubtitleRules()

    def test_a_speaker_change_splits_a_sentence(self) -> None:
        words = [
            Word("Are", 0.0, 0.3, "speaker-1"),
            Word("you", 0.3, 0.6, "speaker-1"),
            Word("sure?", 0.6, 0.9, "speaker-1"),
            Word("Yes", 1.0, 1.3, "speaker-2"),
            Word("I", 1.3, 1.5, "speaker-2"),
            Word("am", 1.5, 1.8, "speaker-1"),
        ]
        got = [(t.text, s) for t, s in segment_words_by_speaker(words, self.RULES)]
        assert got == [
            ("Are you sure?", "speaker-1"),
            ("Yes I", "speaker-2"),
            ("am", "speaker-1"),
        ]

    def test_without_speakers_segmentation_is_unchanged(self) -> None:
        words = [Word("Hello", 0.0, 0.4), Word("there.", 0.4, 0.8)]
        got = segment_words_by_speaker(words, self.RULES)
        assert [(t.text, s) for t, s in got] == [("Hello there.", None)]

    def test_no_segment_ever_mixes_speakers(self) -> None:
        words = [
            Word(f"w{i}", i * 0.3, i * 0.3 + 0.25, f"speaker-{(i // 7) % 3 + 1}")
            for i in range(200)
        ]
        segments = segment_words_by_speaker(words, self.RULES)
        by_start = {w.start_s: w.speaker for w in words}
        for text, speaker in segments:
            starts = [s for s in by_start if text.start_s <= s <= text.end_s - 0.25]
            assert {by_start[s] for s in starts} == {speaker}
