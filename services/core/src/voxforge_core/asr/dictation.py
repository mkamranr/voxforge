"""Live dictation: audio in, stable text out.

Ties the sliding window to the partial assembler. Whisper needs a few seconds
of audio to be accurate, and the user wants text sooner than that, so the
session re-transcribes a growing window on a cadence and lets local agreement
decide what is safe to display permanently.

Everything about *when* to transcribe lives here rather than in the WebSocket
handler, so the pacing can be tested without a socket, a browser, or a clock
that runs at real speed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from voxforge_core.asr.partials import PartialAssembler, PartialUpdate
from voxforge_core.audio.wav import AudioBuffer

__all__ = ["DictationSession", "DictationTuning"]


@dataclass(frozen=True, slots=True)
class DictationTuning:
    """How often to transcribe, and over how much audio."""

    #: Seconds between transcription passes. Below about 0.7 s the passes queue
    #: behind each other on a CPU at RTF 0.17; above about 2 s the text lags
    #: far enough behind the voice to feel broken.
    interval_seconds: float = 1.0

    #: How much recent audio each pass sees. Long enough for Whisper to have
    #: sentence context, short enough that a pass stays well inside the
    #: interval. Fifteen seconds at RTF 0.17 is about 2.5 s of work, which does
    #: not fit in a 1 s interval -- so the window is trimmed once text is
    #: committed, and this is the ceiling rather than the usual size.
    max_window_seconds: float = 15.0

    #: Never transcribe less than this; Whisper is poor on very short clips and
    #: wastes a pass producing something the assembler will not commit.
    min_window_seconds: float = 1.0

    #: Audio kept behind the last committed word, so the next pass has context
    #: for the word that follows it.
    context_seconds: float = 2.0

    #: How much of the recording to retain in full for the final pass. At
    #: 16 kHz float32 this is about 3.8 MB per minute, so ten minutes costs
    #: ~38 MB -- trivial for a dictation session and worth it, because a single
    #: pass over the whole recording produces a far better final transcript
    #: than stitching windows together. Past the cap the session falls back to
    #: the stitched text rather than growing without limit.
    full_retention_seconds: float = 600.0


@dataclass
class DictationSession:
    """One dictation, from the first sample to the final transcript.

    Not thread-safe. One session belongs to one connection.
    """

    sample_rate: int
    tuning: DictationTuning = field(default_factory=DictationTuning)
    _assembler: PartialAssembler = field(default_factory=PartialAssembler)
    _buffer: list[NDArray[np.float32]] = field(default_factory=list)
    _buffered_samples: int = 0
    #: Samples dropped from the front of the window after commitment. Kept so
    #: timings can be reported against the whole recording rather than the
    #: window.
    _dropped_samples: int = 0
    _last_pass: float = 0.0
    _total_samples: int = 0
    #: The whole recording, retained separately from the sliding window so the
    #: final pass can see all of it. Set to None once the cap is exceeded.
    _full: list[NDArray[np.float32]] | None = field(default_factory=list)

    @property
    def committed_text(self) -> str:
        """Text that has been agreed and will not change."""
        return self._assembler.committed_text

    @property
    def recorded_seconds(self) -> float:
        """How much audio has arrived in total."""
        return self._total_samples / self.sample_rate if self.sample_rate else 0.0

    @property
    def has_full_recording(self) -> bool:
        """Whether the whole recording is still retained."""
        return self._full is not None

    @property
    def window_seconds(self) -> float:
        """How much audio the next pass would see."""
        return self._buffered_samples / self.sample_rate if self.sample_rate else 0.0

    def add_audio(self, samples: NDArray[np.float32]) -> None:
        """Append captured audio."""
        if samples.size == 0:
            return
        block = samples.astype(np.float32, copy=False)
        self._buffer.append(block)
        self._buffered_samples += int(block.size)
        self._total_samples += int(block.size)

        if self._full is not None:
            self._full.append(block)
            if self.recorded_seconds > self.tuning.full_retention_seconds:
                # Dropped rather than trimmed: a partial "full" recording would
                # be worse than none, because the final pass would silently
                # transcribe only the tail and look authoritative doing it.
                self._full = None

    def full_recording(self) -> AudioBuffer | None:
        """The whole recording, if it is still retained."""
        if self._full is None or not self._full:
            return None
        return AudioBuffer(np.concatenate(self._full), self.sample_rate)

    def should_transcribe(self, *, now: float | None = None) -> bool:
        """Whether enough time and enough audio have accumulated.

        ``now`` is injectable so pacing can be tested without sleeping.
        """
        if self.window_seconds < self.tuning.min_window_seconds:
            return False
        current = time.monotonic() if now is None else now
        return (current - self._last_pass) >= self.tuning.interval_seconds

    def window(self) -> AudioBuffer:
        """The audio the next pass should see."""
        if not self._buffer:
            return AudioBuffer(np.zeros(0, dtype=np.float32), self.sample_rate)

        joined = np.concatenate(self._buffer)
        limit = int(self.tuning.max_window_seconds * self.sample_rate)
        if joined.size > limit:
            # Trim from the front. The assembler already holds whatever was
            # committed, so dropping that audio loses nothing -- and keeping it
            # would make every pass slower than the last until dictation
            # stopped keeping up with speech.
            dropped = joined.size - limit
            joined = joined[dropped:]
            self._buffer = [joined]
            self._buffered_samples = int(joined.size)
            self._dropped_samples += dropped

        return AudioBuffer(joined, self.sample_rate)

    def accept(self, hypothesis: str, *, now: float | None = None) -> PartialUpdate:
        """Feed a transcription of the current window back in."""
        self._last_pass = time.monotonic() if now is None else now
        update = self._assembler.push(hypothesis)

        if update.advanced:
            self._trim_committed_audio()

        return update

    def _trim_committed_audio(self) -> None:
        """Drop audio the assembler has already committed.

        Keeps ``context_seconds`` behind the cut so the next pass still has
        enough to get the following word right. Without this the window grows
        until every pass takes longer than the interval and the transcript
        falls further behind the speaker with each one.
        """
        keep = int(
            (self.tuning.min_window_seconds + self.tuning.context_seconds)
            * self.sample_rate
        )
        if self._buffered_samples <= keep:
            return

        joined = (
            np.concatenate(self._buffer) if len(self._buffer) > 1 else self._buffer[0]
        )
        dropped = joined.size - keep
        trimmed = joined[dropped:]
        self._buffer = [trimmed]
        self._buffered_samples = int(trimmed.size)
        self._dropped_samples += dropped

    def finish(self, hypothesis: str | None = None) -> str:
        """Stop, commit everything, and return the final transcript.

        When ``hypothesis`` is a transcription of the *whole* recording rather
        than of the last window, pass it through :meth:`final_from_full`
        instead -- stitching a full transcript onto committed window text
        duplicates the overlap.
        """
        return self._assembler.finish(hypothesis)

    def final_from_full(self, transcript: str) -> str:
        """Use a transcription of the entire recording as the final text.

        Replaces the stitched result outright rather than merging with it.

        The stitching bug this fixes was visible in real output: once the
        sliding window had discarded the start of the recording, the last pass
        saw only a fragment, and its imperfect overlap with already-committed
        text produced duplicated phrases -- "speech synthesis and speech Each
        synthesis and speech recognition". A single pass over the whole
        recording has no seam to get wrong, and Whisper punctuates it better
        for having the full context.
        """
        cleaned = transcript.strip()
        if not cleaned:
            # Nothing better on offer; the stitched text is still the honest
            # best guess.
            return self._assembler.finish()

        self._assembler.reset()
        self._assembler.push(cleaned)
        return self._assembler.finish()

    def reset(self) -> None:
        """Start over."""
        self._assembler.reset()
        self._full = []
        self._buffer.clear()
        self._buffered_samples = 0
        self._dropped_samples = 0
        self._total_samples = 0
        self._last_pass = 0.0


def pcm16_to_float32(payload: bytes) -> NDArray[np.float32]:
    """Decode little-endian 16-bit PCM into the range the pipeline uses.

    An odd-length payload is truncated rather than rejected: a dropped byte in
    a stream should cost one sample, not the connection.
    """
    usable = len(payload) - (len(payload) % 2)
    if usable <= 0:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(payload[:usable], dtype="<i2").astype(np.float32) / 32768.0


def make_progress_reporter(
    send: Callable[[str, str, bool], None],
) -> Callable[[PartialUpdate], None]:
    """Adapt partial updates to a send function."""

    def report(update: PartialUpdate) -> None:
        send(update.committed, update.tentative, update.advanced)

    return report
