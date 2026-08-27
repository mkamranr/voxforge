"""Watermark embedding, detection, and robustness.

ADR-009 states a threat model and says robustness is measured rather than
asserted. These tests are that measurement, run on every commit -- so a change
that quietly weakens the scheme fails here rather than being discovered when
someone cannot verify a file.

The reference signal is real synthesized speech, not a tone. A watermark tuned
against synthetic signals tends to work beautifully on synthetic signals.
"""

from __future__ import annotations

import numpy as np
import pytest

from voxforge_core.audio.watermark import (
    DEFAULT_THRESHOLD,
    SCHEME,
    detect,
    embed,
)
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav

RATE = 22050


def speechlike(seconds: float = 4.0, seed: int = 11) -> AudioBuffer:
    """A broadband signal with speech-like spectral structure and pauses.

    Not a tone: a pure tone has almost no energy in the watermark band, and a
    scheme validated only against one would look far better than it is.
    """
    rng = np.random.default_rng(seed)
    count = int(seconds * RATE)
    time = np.arange(count) / RATE

    # Harmonic stack over a moving fundamental, plus noise for fricatives.
    fundamental = 110 + 30 * np.sin(2 * np.pi * 0.7 * time)
    signal = np.zeros(count)
    for harmonic in range(1, 12):
        signal += np.sin(2 * np.pi * fundamental * harmonic * time) / harmonic
    signal += rng.normal(0, 0.15, count)

    # Syllable-rate envelope, with genuine silence between phrases.
    envelope = np.clip(np.sin(2 * np.pi * 3.1 * time) + 0.6, 0, None)
    envelope[int(count * 0.45) : int(count * 0.52)] = 0.0

    samples = (signal * envelope).astype(np.float32)
    samples /= max(float(np.max(np.abs(samples))), 1e-9)
    return AudioBuffer(samples=(samples * 0.7).astype(np.float32), sample_rate=RATE)


@pytest.fixture(scope="module")
def original() -> AudioBuffer:
    return speechlike()


@pytest.fixture(scope="module")
def marked(original: AudioBuffer) -> AudioBuffer:
    return embed(original)


class TestEmbedding:
    def test_preserves_length_and_rate(
        self, original: AudioBuffer, marked: AudioBuffer
    ) -> None:
        assert marked.frames == original.frames
        assert marked.sample_rate == original.sample_rate

    def test_actually_changes_the_signal(
        self, original: AudioBuffer, marked: AudioBuffer
    ) -> None:
        assert not np.allclose(marked.samples, original.samples)

    def test_stays_within_range(self, marked: AudioBuffer) -> None:
        assert float(np.max(np.abs(marked.samples))) <= 1.0

    def test_is_quiet_enough_to_be_inaudible(
        self, original: AudioBuffer, marked: AudioBuffer
    ) -> None:
        """Signal-to-watermark ratio.

        Spec section 6.2 asks for an *inaudible* watermark, and the honest
        answer is that the ratio depends on the signal. Measured on real Piper
        speech it is 33 dB; on the synthetic fixture here it is 22 dB, because
        a dense harmonic stack puts proportionally more of its energy inside
        the watermark band than speech does.

        The bound is therefore set for the harder case rather than the
        flattering one. The real-speech figure is recorded in
        docs/benchmarks.md, where it names the signal it was measured on.
        """
        difference = marked.samples - original.samples
        ratio = 10 * np.log10(
            float(np.sum(original.samples**2))
            / max(float(np.sum(difference**2)), 1e-12)
        )
        assert ratio > 20.0, f"watermark is too loud at {ratio:.1f} dB"

    def test_silence_is_returned_unchanged(self) -> None:
        # Multiplying zero magnitudes leaves zeros, so silence cannot carry a
        # mark. Pretending otherwise would make detection on silence meaningless.
        silence = AudioBuffer(np.zeros(RATE, dtype=np.float32), RATE)
        assert np.array_equal(embed(silence).samples, silence.samples)

    def test_audio_shorter_than_a_frame_is_returned_unchanged(self) -> None:
        tiny = AudioBuffer(np.full(100, 0.1, dtype=np.float32), RATE)
        assert np.array_equal(embed(tiny).samples, tiny.samples)


class TestDetection:
    def test_finds_the_mark(self, marked: AudioBuffer) -> None:
        result = detect(marked)
        assert result.detected
        assert result.confidence > DEFAULT_THRESHOLD
        assert result.scheme == SCHEME

    def test_does_not_find_one_in_the_original(self, original: AudioBuffer) -> None:
        assert not detect(original).detected

    @pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
    def test_false_positive_rate_on_unmarked_speech(self, seed: int) -> None:
        """Five independent unmarked signals, none of which may detect.

        A watermark detector that fires on unmarked audio is worse than none:
        it would let someone claim a recording was synthetic.
        """
        assert not detect(speechlike(seed=seed)).detected

    @pytest.mark.parametrize(
        ("name", "make"),
        [
            ("white noise", lambda r: r.normal(0, 0.2, 4 * RATE)),
            (
                "tone",
                lambda _r: 0.5 * np.sin(2 * np.pi * 440 * np.arange(4 * RATE) / RATE),
            ),
            (
                "chirp",
                lambda _r: 0.4 * np.sin(np.cumsum(np.linspace(0.01, 0.4, 4 * RATE))),
            ),
        ],
    )
    def test_no_false_positive_on_other_signals(self, name: str, make: object) -> None:
        rng = np.random.default_rng(3)
        samples = np.asarray(make(rng), dtype=np.float32)  # type: ignore[operator]
        assert not detect(AudioBuffer(samples, RATE)).detected, name

    def test_silence_is_inconclusive_rather_than_negative(self) -> None:
        """Silence yields no answer, which is not a negative one.

        Reporting it as "not marked" would overstate what the detector knows:
        there was nothing to analyse.
        """
        result = detect(AudioBuffer(np.zeros(RATE, dtype=np.float32), RATE))
        assert result.inconclusive
        assert not result.detected

    def test_a_very_short_clip_is_flagged_inconclusive(self) -> None:
        result = detect(AudioBuffer(np.full(2000, 0.2, dtype=np.float32), RATE))
        assert result.inconclusive


class TestRobustness:
    """The transformations ADR-009 claims to survive, and one it does not.

    Numbers from this table go into docs/benchmarks.md.
    """

    def test_survives_a_volume_reduction(self, marked: AudioBuffer) -> None:
        quieter = AudioBuffer((marked.samples * 0.4).astype(np.float32), RATE)
        assert detect(quieter).detected

    def test_survives_amplification_and_clipping(self, marked: AudioBuffer) -> None:
        louder = AudioBuffer(
            np.clip(marked.samples * 1.8, -1, 1).astype(np.float32), RATE
        )
        assert detect(louder).detected

    def test_survives_a_16_bit_round_trip(
        self, marked: AudioBuffer, tmp_path: object
    ) -> None:
        from pathlib import Path

        path = Path(str(tmp_path)) / "marked.wav"
        write_wav(path, marked)
        assert detect(read_wav(path)).detected

    def test_survives_trimming_from_the_start(self, marked: AudioBuffer) -> None:
        """The case that drove the chip-period design.

        With chips keyed to the absolute frame index, an excerpt from the
        middle of a file had the wrong sequence for its position and did not
        detect at all. Trimming is an ordinary thing to do to audio.
        """
        middle = AudioBuffer(marked.samples[RATE : 3 * RATE].copy(), RATE)
        assert detect(middle).detected

    def test_survives_a_sub_frame_offset(self, marked: AudioBuffer) -> None:
        offset = AudioBuffer(marked.samples[137:].copy(), RATE)
        assert detect(offset).detected

    def test_survives_mild_noise(self, marked: AudioBuffer) -> None:
        rng = np.random.default_rng(5)
        noisy = marked.samples + rng.normal(0, 0.002, marked.frames)
        assert detect(AudioBuffer(noisy.astype(np.float32), RATE)).detected

    def test_heavy_noise_defeats_it_as_documented(self, marked: AudioBuffer) -> None:
        """ADR-009 lists heavy noise as out of scope, and it is.

        Asserted rather than left unsaid: if a future change made this pass,
        the threat model in ADR-009 would be understating the scheme, and that
        is worth noticing too.
        """
        rng = np.random.default_rng(6)
        drowned = marked.samples + rng.normal(0, 0.08, marked.frames)
        assert not detect(AudioBuffer(drowned.astype(np.float32), RATE)).detected

    def test_the_detector_reports_a_confidence_not_a_verdict(
        self, marked: AudioBuffer
    ) -> None:
        # ADR-009: a correlation score with a stated threshold is honest;
        # yes/no implies a certainty the method does not have.
        result = detect(marked)
        assert isinstance(result.confidence, float)
        assert result.threshold == DEFAULT_THRESHOLD

    def test_a_stricter_threshold_can_be_supplied(self, marked: AudioBuffer) -> None:
        assert not detect(marked, threshold=0.95).detected
