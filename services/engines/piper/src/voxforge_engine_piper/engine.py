"""Piper synthesis, wrapped so the worker loop stays about the protocol.

Nothing here knows about JSON or stdin. Keeping the audio work separate from
the transport means it can be exercised directly, which matters because the
transport is the part that is awkward to test.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["PiperEngine", "SynthesisResult"]


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    """What one synthesis produced."""

    sample_rate: int
    duration_seconds: float
    frames: int


class PiperEngine:
    """A loaded Piper voice.

    One voice at a time. Loading costs about two seconds on a 2016 Intel CPU,
    so the process is kept warm between requests rather than reloading per
    call; the supervisor unloads on an idle timeout instead.
    """

    def __init__(self) -> None:
        """Create an engine with no voice loaded."""
        self._voice: Any = None
        self._model_path: Path | None = None

    @property
    def loaded(self) -> bool:
        """Whether a voice is in memory."""
        return self._voice is not None

    @property
    def model_path(self) -> Path | None:
        """Path of the loaded voice, or ``None``."""
        return self._model_path

    def load(self, model_path: Path) -> int:
        """Load a voice, returning its sample rate.

        Reloading the same path is a no-op: the supervisor may send `load`
        defensively before a synthesis, and paying two seconds for that would
        be a needless cost on every request.
        """
        if self._voice is not None and self._model_path == model_path:
            return self.sample_rate

        if not model_path.is_file():
            raise FileNotFoundError(f"voice model not found: {model_path}")

        # Imported here rather than at module scope so that a missing or broken
        # ONNX Runtime surfaces as a `load` failure with a real message, not as
        # an import error before the worker can speak the protocol at all.
        from piper import PiperVoice

        self._voice = PiperVoice.load(str(model_path))
        self._model_path = model_path
        return self.sample_rate

    @property
    def sample_rate(self) -> int:
        """Output sample rate of the loaded voice, in Hz."""
        if self._voice is None:
            raise RuntimeError("no voice loaded")
        rate = self._voice.config.sample_rate
        return int(rate)

    def unload(self) -> None:
        """Drop the voice and its memory."""
        self._voice = None
        self._model_path = None

    def synthesize(
        self,
        text: str,
        output_path: Path,
        *,
        length_scale: float | None = None,
        noise_scale: float | None = None,
        noise_w: float | None = None,
    ) -> SynthesisResult:
        """Render ``text`` to a mono 16-bit WAV at ``output_path``.

        Writing a file rather than returning bytes is the side channel ADR-011
        describes: PCM through the JSON pipe would cost a third more bytes in
        base64 plus a copy each way.
        """
        if self._voice is None:
            raise RuntimeError("no voice loaded")
        if not text.strip():
            raise ValueError("cannot synthesize empty text")

        config = self._synthesis_config(length_scale, noise_scale, noise_w)
        chunks = list(
            self._voice.synthesize(text, syn_config=config)
            if config is not None
            else self._voice.synthesize(text)
        )
        if not chunks:
            raise RuntimeError("engine produced no audio")

        rate = int(chunks[0].sample_rate)
        pcm = b"".join(chunk.audio_int16_bytes for chunk in chunks)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(pcm)

        frames = len(pcm) // 2
        return SynthesisResult(
            sample_rate=rate,
            duration_seconds=frames / rate if rate else 0.0,
            frames=frames,
        )

    @staticmethod
    def _synthesis_config(
        length_scale: float | None,
        noise_scale: float | None,
        noise_w: float | None,
    ) -> Any:
        """Build Piper's config object, or None to use the voice's defaults.

        Returns None when nothing was overridden so the voice's own tuned
        defaults apply -- passing zeros or guesses would quietly change how
        every voice sounds.
        """
        if length_scale is None and noise_scale is None and noise_w is None:
            return None

        from piper import SynthesisConfig

        config = SynthesisConfig()
        if length_scale is not None:
            config.length_scale = length_scale
        if noise_scale is not None:
            config.noise_scale = noise_scale
        if noise_w is not None:
            config.noise_w_scale = noise_w
        return config
