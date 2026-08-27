"""Joining rendered pieces.

Small, but the staged synthesis job depends on it: a bug here shows up as a
take that is subtly the wrong length, which nobody notices until they compare
it against the subtitle timings it was supposed to match.
"""

from __future__ import annotations

import numpy as np
import pytest

from voxforge_core.audio.mixing import concatenate
from voxforge_core.audio.wav import AudioBuffer


def tone(frames: int, rate: int = 22050, value: float = 0.5) -> AudioBuffer:
    """A buffer of a given length in *frames*.

    Frames rather than seconds: int(0.25 * 22050) truncates to 5512, so three
    pieces "summing to a second" are a sample short and an exact assertion
    fails for a reason that has nothing to do with joining.
    """
    return AudioBuffer(
        samples=np.full(frames, value, dtype=np.float32), sample_rate=rate
    )


def test_length_is_the_sum_of_the_parts() -> None:
    pieces = [tone(11025), tone(5512), tone(5513)]

    joined = concatenate(pieces)

    assert joined.frames == sum(piece.frames for piece in pieces)
    assert joined.duration_seconds == pytest.approx(1.0)
    assert joined.sample_rate == 22050


def test_nothing_is_inserted_between_pieces() -> None:
    """The splitter keeps punctuation and the engine renders its own pause.

    Adding silence here would double it, which is audible.
    """
    joined = concatenate([tone(2205, value=0.5), tone(2205, value=0.5)])

    assert joined.frames == tone(4410).frames
    assert float(np.min(np.abs(joined.samples))) == pytest.approx(0.5)


def test_a_single_piece_is_returned_unchanged() -> None:
    only = tone(6615)
    assert concatenate([only]) is only


def test_mismatched_rates_are_refused(*, rate: int = 16000) -> None:
    """One engine, one model, one rate.

    Anything else means two renders were mixed by mistake. Resampling silently
    would hide that and produce audio at the wrong pitch.
    """
    with pytest.raises(ValueError, match="differing rates"):
        concatenate([tone(2205, rate=22050), tone(1600, rate=rate)])


def test_nothing_to_join_is_an_error() -> None:
    """An empty take is not a sensible thing to produce silently."""
    with pytest.raises(ValueError, match="nothing to concatenate"):
        concatenate([])


def test_the_result_stays_float32() -> None:
    """write_wav expects float32; a widened dtype would be silently wrong."""
    joined = concatenate([tone(2205), tone(2205)])
    assert joined.samples.dtype == np.float32
