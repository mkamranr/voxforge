"""Spread-spectrum audio watermarking.

Spec section 6.2 requires an inaudible watermark in all generated audio, on by
default. ADR-009 explains why this is implemented here rather than using
AudioSeal, and -- more importantly -- states the threat model. Read that before
relying on this for anything.

The short version: a pseudorandom chip sequence modulates the magnitude of a
mid-band region of the short-time spectrum. Detection correlates the recovered
modulation with the same sequence. It survives level changes, resampling, and
mild noise. It does not survive time-stretching, heavy denoising, or a
determined person who has read this file.

The detector returns a **confidence**, never a boolean. A correlation score
with a stated threshold is honest; "yes/no" implies a certainty the method does
not have.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from voxforge_core.audio.wav import AudioBuffer

__all__ = [
    "CHIP_PERIOD_HOPS",
    "DEFAULT_THRESHOLD",
    "HOP_SAMPLES",
    "SCHEME",
    "WatermarkResult",
    "detect",
    "embed",
]

#: Recorded in every provenance manifest. A future stronger scheme gets a new
#: name, so audio marked by it is distinguishable rather than silently assumed
#: to carry this one's (weaker) guarantees.
SCHEME = "voxforge-ss-v1"

#: Set from the measured gap, not chosen as a round number. Across every
#: transformation in the M2 robustness table the marked score stays above
#: +0.066, and the worst unmarked score across speech, tones, and noise is
#: +0.014. This sits between them with margin on both sides. The distribution
#: it came from is in docs/benchmarks.md.
DEFAULT_THRESHOLD = 0.035

_FRAME = 1024
_HOP = 512

#: The analysis hop. Audio marked in pieces and laid end to end detects as one
#: marked signal only if each piece starts on a multiple of this, counted from
#: the start of the whole, and was embedded with ``first_frame`` set to match.
#: The detector searches chip phase, not sub-hop alignment.
HOP_SAMPLES = _HOP

#: Mid-band, in Hz. Low enough to survive lossy encoding, which discards high
#: frequencies first; high enough to sit where the ear is least sensitive to
#: small magnitude changes.
_BAND_LOW_HZ = 1500.0
_BAND_HIGH_HZ = 6000.0

#: How many frames before the chip sequence repeats. Measured: 16 gave the
#: widest gap between the worst marked score and the worst unmarked one. See
#: _chips for why a period exists at all.
_CHIP_PERIOD = 16
#: The same period, public: audio cut into pieces whose lengths are multiples
#: of ``CHIP_PERIOD_HOPS * HOP_SAMPLES`` keeps the chip sequence unbroken when
#: the pieces are joined, each marked from its own frame 0 (the book's
#: chapters, ADR-026).
CHIP_PERIOD_HOPS = _CHIP_PERIOD

#: Width of the moving average that estimates the spectral envelope. Chosen by
#: measurement: at 5 bins the smoother absorbs a third of the watermark itself
#: and the separation between marked and unmarked halves; past about 21 it
#: tracks the envelope too loosely and the residual gets noisier. 11 measured
#: best on real speech.
_SMOOTH_BINS = 11

#: Modulation depth. Larger is more robust and more audible. At 0.15 the
#: signal-to-watermark ratio on speech measures around 33 dB, which is well
#: below the level of an artefact anyone notices, and the detection margin is
#: about 30x the unmarked noise floor.
_ALPHA = 0.15

#: Fixed, and deliberately not secret. ADR-009 states that this is not an
#: adversarially robust watermark: a public key makes the detector shippable
#: and interoperable, which is worth more here than an obscurity that would not
#: survive reading the source anyway.
_KEY = 0x564F5846  # "VOXF"


@dataclass(frozen=True, slots=True)
class WatermarkResult:
    """What the detector concluded."""

    #: Normalised correlation, roughly -1..1. Higher means more likely marked.
    confidence: float
    #: Whether the confidence cleared the threshold it was compared against.
    detected: bool
    threshold: float
    scheme: str
    #: How many analysis frames contributed. A very short clip yields few, and
    #: the confidence is correspondingly less meaningful.
    frames_analysed: int

    @property
    def inconclusive(self) -> bool:
        """Too little audio to say anything.

        Reported separately from "not detected", because "we could not tell"
        and "this was not marked" are different answers and conflating them
        would overstate the detector.
        """
        return self.frames_analysed < 8


def _band_bins(sample_rate: int) -> tuple[int, int]:
    """Spectrum bin range covering the watermark band."""
    resolution = sample_rate / _FRAME
    low = max(1, int(_BAND_LOW_HZ / resolution))
    high = min(_FRAME // 2, int(_BAND_HIGH_HZ / resolution))
    return low, max(low + 1, high)


def _chips(width: int) -> NDArray[np.float32]:
    """The +/-1 sequence, as ``_CHIP_PERIOD`` rows cycled across frames.

    The period is the whole design, and both extremes were measured before
    settling on it:

    - **A different sequence per frame** (unbounded period) gives excellent
      rejection of unmarked audio, because a signal's own spectral features
      correlate with a different random vector each frame and average to zero.
      But the chips are then keyed to the absolute frame index, so a clip taken
      from the middle of a file has the wrong sequence for its position and
      does not detect at all. Trimming is an ordinary thing to do to audio.
    - **One fixed vector for every frame** survives trimming from anywhere, but
      a signal's spectral shape then correlates with the *same* vector in every
      frame, and nothing averages out. Measured: a 440 Hz tone scored -0.14
      against marked speech at +0.056 -- no usable threshold exists between
      them.

    A short repeating period gets both. The detector tries all
    ``_CHIP_PERIOD`` phases and takes the best, so alignment is recovered
    wherever the excerpt starts, while the per-frame variation within a period
    still averages away the signal's own structure.

    Regenerated rather than stored: the sequence is a function of the key and
    the band width, so embedder and detector agree without shipping it.
    """
    generator = np.random.default_rng(_KEY)
    chosen = generator.choice(
        np.array([-1.0, 1.0], dtype=np.float32), size=(_CHIP_PERIOD, width)
    )
    return chosen.astype(np.float32)


def _frame_signal(samples: NDArray[np.float32]) -> NDArray[np.float32]:
    """Split into overlapping analysis frames."""
    if len(samples) < _FRAME:
        return np.empty((0, _FRAME), dtype=np.float32)
    count = 1 + (len(samples) - _FRAME) // _HOP
    indices = np.arange(_FRAME)[None, :] + _HOP * np.arange(count)[:, None]
    framed: NDArray[np.float32] = samples[indices].astype(np.float32)
    return framed


def embed(
    buffer: AudioBuffer, *, alpha: float = _ALPHA, first_frame: int = 0
) -> AudioBuffer:
    """Return a watermarked copy.

    ``first_frame`` is where this buffer will sit in a longer signal, in hops
    (see ``HOP_SAMPLES``). The dub's voice track is marked a line at a time
    to bound memory, and with each line's chips continuing the track's
    sequence, the result is the same as marking the whole track at once.

    Silence is returned unchanged: multiplying zero magnitudes by anything
    leaves zeros, so marking it is impossible, and pretending otherwise would
    make the detector's answer on silence meaningless.
    """
    samples = buffer.samples.astype(np.float32, copy=True)
    if buffer.peak() == 0.0:
        return AudioBuffer(samples=samples, sample_rate=buffer.sample_rate)

    frames = _frame_signal(samples)
    if frames.shape[0] == 0:
        return AudioBuffer(samples=samples, sample_rate=buffer.sample_rate)

    low, high = _band_bins(buffer.sample_rate)
    window = np.hanning(_FRAME).astype(np.float32)
    chips = _chips(high - low)

    output = np.zeros(len(samples), dtype=np.float32)
    weights = np.zeros(len(samples), dtype=np.float32)

    for index in range(frames.shape[0]):
        spectrum = np.fft.rfft(frames[index] * window)
        magnitude = np.abs(spectrum)
        phase = np.angle(spectrum)

        # Multiplicative, so the change scales with the local signal level: a
        # loud frame absorbs it inaudibly and a quiet frame is barely touched.
        # An additive mark would be plainly audible in quiet passages.
        chip = chips[(first_frame + index) % _CHIP_PERIOD]
        magnitude[low:high] *= 1.0 + alpha * chip

        rebuilt = np.fft.irfft(magnitude * np.exp(1j * phase), n=_FRAME)
        start = index * _HOP
        output[start : start + _FRAME] += rebuilt.astype(np.float32) * window
        weights[start : start + _FRAME] += window * window

    # Overlap-add normalisation. Without it the crossfade regions are louder
    # than the rest and the result has a periodic amplitude ripple.
    covered = weights > 1e-6
    output[covered] /= weights[covered]
    output[~covered] = samples[~covered]

    return AudioBuffer(
        samples=np.clip(output, -1.0, 1.0).astype(np.float32),
        sample_rate=buffer.sample_rate,
    )


def detect(
    buffer: AudioBuffer, *, threshold: float = DEFAULT_THRESHOLD
) -> WatermarkResult:
    """Look for the watermark.

    Returns a confidence rather than a verdict; see ADR-009.
    """
    samples = buffer.samples.astype(np.float32, copy=False)
    frames = _frame_signal(samples)

    if frames.shape[0] == 0 or buffer.peak() == 0.0:
        return WatermarkResult(
            confidence=0.0,
            detected=False,
            threshold=threshold,
            scheme=SCHEME,
            frames_analysed=0,
        )

    low, high = _band_bins(buffer.sample_rate)
    window = np.hanning(_FRAME).astype(np.float32)
    chips = _chips(high - low)

    # Residuals are computed once and reused across every phase hypothesis;
    # only the correlation is repeated, so the phase search costs almost
    # nothing next to the transforms.
    residuals: list[NDArray[np.float32] | None] = []

    for index in range(frames.shape[0]):
        band = np.abs(np.fft.rfft(frames[index] * window))[low:high]
        if not np.any(band > 1e-8):
            residuals.append(None)
            continue

        # The signal's own spectral shape dwarfs the modulation, so it is
        # removed first: a smoothed copy of the band approximates what the
        # magnitude would have been unmarked, and the residual is what the
        # watermark contributed.
        log_band = np.log(band + 1e-8)
        smoothed = np.convolve(
            log_band, np.ones(_SMOOTH_BINS) / _SMOOTH_BINS, mode="same"
        )
        residual = log_band - smoothed

        spread = float(np.std(residual))
        residuals.append(
            (residual / spread).astype(np.float32) if spread > 1e-6 else None
        )

    usable = sum(1 for residual in residuals if residual is not None)
    if usable == 0:
        return WatermarkResult(
            confidence=0.0,
            detected=False,
            threshold=threshold,
            scheme=SCHEME,
            frames_analysed=0,
        )

    best = -1.0
    for phase in range(_CHIP_PERIOD):
        scores = [
            float(np.mean(residual * chips[(index + phase) % _CHIP_PERIOD]))
            for index, residual in enumerate(residuals)
            if residual is not None
        ]
        best = max(best, float(np.mean(scores)))

    confidence = best
    return WatermarkResult(
        confidence=confidence,
        detected=confidence >= threshold,
        threshold=threshold,
        scheme=SCHEME,
        frames_analysed=usable,
    )
