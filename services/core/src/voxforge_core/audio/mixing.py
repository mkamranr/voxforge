"""Joining buffers.

One function, in audio rather than in synthesis, because it needs nothing from
the service: a test for "does joining preserve duration" should not have to
build an engine, a model manager, and a database to ask.
"""

from __future__ import annotations

import numpy as np

from voxforge_core.audio.wav import AudioBuffer

__all__ = ["concatenate"]


def concatenate(pieces: list[AudioBuffer]) -> AudioBuffer:
    """Join rendered pieces into one buffer.

    Used by the staged synthesis job, which renders a sentence at a time so it
    can checkpoint between them. Joining is a plain function rather than a
    method because it needs nothing from the service, and a test for "does
    concatenation preserve duration" should not have to build one.

    Nothing is inserted between pieces. The sentence splitter keeps trailing
    punctuation and the engine renders its own pause, so adding silence here
    would double it.
    """
    if not pieces:
        raise ValueError("nothing to concatenate")

    rates = {piece.sample_rate for piece in pieces}
    if len(rates) != 1:
        # One engine, one model, one rate. Anything else means two renders were
        # mixed by mistake, and resampling silently would hide that.
        raise ValueError(f"cannot join buffers with differing rates: {sorted(rates)}")

    if len(pieces) == 1:
        return pieces[0]

    return AudioBuffer(
        samples=np.concatenate([piece.samples for piece in pieces]),
        sample_rate=pieces[0].sample_rate,
    )
