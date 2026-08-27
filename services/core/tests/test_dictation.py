"""Dictation pacing and window management.

The transcription itself is Whisper's problem. What is testable here -- and
what determines whether dictation feels responsive or broken -- is when a pass
runs, how much audio it sees, and whether the window stays bounded as someone
keeps talking.

Time is injected throughout, so pacing is tested without sleeping.
"""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pytest

from voxforge_core.asr.dictation import (
    DictationSession,
    DictationTuning,
    pcm16_to_float32,
)

RATE = 16000


def seconds(count: float) -> np.ndarray:
    """A block of quiet noise of the given length."""
    rng = np.random.default_rng(3)
    return rng.normal(0, 0.05, int(count * RATE)).astype(np.float32)


class TestPcmDecoding:
    def test_decodes_little_endian_16_bit(self) -> None:
        payload = np.array([0, 16384, -16384], dtype="<i2").tobytes()
        decoded = pcm16_to_float32(payload)
        assert decoded[0] == pytest.approx(0.0)
        assert decoded[1] == pytest.approx(0.5, abs=1e-4)
        assert decoded[2] == pytest.approx(-0.5, abs=1e-4)

    def test_an_odd_byte_costs_one_sample_not_the_stream(self) -> None:
        # A dropped byte mid-stream should not end the connection.
        payload = np.array([1000, 2000], dtype="<i2").tobytes() + b"\x01"
        assert len(pcm16_to_float32(payload)) == 2

    def test_empty_input_is_empty_output(self) -> None:
        assert len(pcm16_to_float32(b"")) == 0


class TestPacing:
    def test_does_not_transcribe_before_there_is_enough_audio(self) -> None:
        """Whisper is poor on very short clips.

        A pass over 200 ms wastes work producing something the assembler will
        not commit anyway.
        """
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(0.4))
        assert not session.should_transcribe(now=100.0)

    def test_transcribes_once_there_is_enough(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(1.5))
        assert session.should_transcribe(now=100.0)

    def test_waits_the_interval_between_passes(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))
        session.accept("hello", now=100.0)

        assert not session.should_transcribe(now=100.5)
        assert session.should_transcribe(now=101.1)

    def test_the_interval_is_configurable(self) -> None:
        session = DictationSession(
            sample_rate=RATE, tuning=DictationTuning(interval_seconds=0.25)
        )
        session.add_audio(seconds(2.0))
        session.accept("hello", now=100.0)
        assert session.should_transcribe(now=100.3)


class TestWindowBounding:
    def test_the_window_never_exceeds_the_maximum(self) -> None:
        """The failure this prevents is gradual and nasty.

        An unbounded window makes every pass slower than the last, so the
        transcript falls further behind the speaker the longer they talk --
        which reads as the feature degrading rather than as a bug.
        """
        tuning = DictationTuning(max_window_seconds=5.0)
        session = DictationSession(sample_rate=RATE, tuning=tuning)

        for _ in range(20):
            session.add_audio(seconds(1.0))
            session.window()

        assert session.window_seconds <= 5.0 + 0.01

    def test_total_recorded_time_still_counts_everything(self) -> None:
        # Trimming the window must not make the session forget how long the
        # recording is.
        session = DictationSession(
            sample_rate=RATE, tuning=DictationTuning(max_window_seconds=3.0)
        )
        for _ in range(10):
            session.add_audio(seconds(1.0))
            session.window()

        assert session.recorded_seconds == pytest.approx(10.0, abs=0.01)

    def test_committing_trims_the_window(self) -> None:
        """Audio behind committed text is not needed again.

        Keeping it would grow the window until passes stopped fitting in the
        interval.
        """
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(8.0))
        before = session.window_seconds

        session.accept("one two three", now=100.0)
        session.accept("one two three four", now=101.0)

        assert session.window_seconds < before

    def test_context_is_kept_behind_the_commit_point(self) -> None:
        # The next pass needs enough audio to get the following word right.
        tuning = DictationTuning(min_window_seconds=1.0, context_seconds=2.0)
        session = DictationSession(sample_rate=RATE, tuning=tuning)
        session.add_audio(seconds(10.0))

        session.accept("one two", now=100.0)
        session.accept("one two three", now=101.0)

        assert session.window_seconds >= 2.0

    def test_an_empty_session_yields_an_empty_window(self) -> None:
        window = DictationSession(sample_rate=RATE).window()
        assert window.frames == 0
        assert window.sample_rate == RATE


class TestTranscriptAssembly:
    def test_agreed_text_accumulates(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))

        session.accept("hello there", now=100.0)
        update = session.accept("hello there friend", now=101.0)

        assert update.committed == "hello there"
        assert session.committed_text == "hello there"

    def test_committed_text_is_never_rewritten(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))

        seen: list[str] = []
        for index, hypothesis in enumerate(
            ["the cat", "the cat sat", "the cat sat on", "the cat sat on the mat"]
        ):
            seen.append(session.accept(hypothesis, now=100.0 + index).committed)

        for earlier, later in pairwise(seen):
            assert later.startswith(earlier)

    def test_finish_returns_everything(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))
        session.accept("hello", now=100.0)
        session.accept("hello world", now=101.0)

        assert session.finish() == "hello world"

    def test_the_full_recording_is_retained_for_the_final_pass(self) -> None:
        """The fix for a duplication bug seen in real output.

        Once the sliding window discards the start of a recording, the last
        pass sees only a fragment, and stitching its imperfect overlap onto
        committed text produced "speech synthesis and speech Each synthesis and
        speech recognition". A single pass over the whole recording has no seam
        to get wrong.
        """
        session = DictationSession(
            sample_rate=RATE, tuning=DictationTuning(max_window_seconds=3.0)
        )
        for _ in range(8):
            session.add_audio(seconds(1.0))
            session.window()

        assert session.window_seconds <= 3.01
        full = session.full_recording()
        assert full is not None
        assert full.duration_seconds == pytest.approx(8.0, abs=0.01)

    def test_a_full_pass_replaces_the_stitched_text_outright(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))
        session.accept("the boundary between speech", now=100.0)
        session.accept("the boundary between speech synthesis", now=101.0)

        final = session.final_from_full(
            "The boundary between speech synthesis and speech recognition."
        )

        assert final == "The boundary between speech synthesis and speech recognition."
        assert "speech synthesis and speech synthesis" not in final

    def test_an_empty_full_pass_falls_back_to_the_stitched_text(self) -> None:
        # Nothing better on offer; losing the transcript would be worse.
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(2.0))
        session.accept("hello", now=100.0)
        session.accept("hello world", now=101.0)

        assert session.final_from_full("   ") == "hello world"

    def test_retention_stops_past_the_cap(self) -> None:
        """A partial "full" recording would be worse than none.

        The final pass would silently transcribe only the tail while looking
        authoritative, so retention is dropped entirely rather than trimmed.
        """
        session = DictationSession(
            sample_rate=RATE, tuning=DictationTuning(full_retention_seconds=3.0)
        )
        for _ in range(5):
            session.add_audio(seconds(1.0))

        assert not session.has_full_recording
        assert session.full_recording() is None

    def test_reset_clears_audio_and_text(self) -> None:
        session = DictationSession(sample_rate=RATE)
        session.add_audio(seconds(3.0))
        session.accept("hello", now=100.0)
        session.accept("hello world", now=101.0)

        session.reset()

        assert session.committed_text == ""
        assert session.recorded_seconds == 0.0
        assert session.window_seconds == 0.0
        assert session.has_full_recording
