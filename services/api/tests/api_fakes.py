"""Engines replaced, for the API tests that need speech and transcription.

Speech is a tone whose length follows ``length_scale``, with noise enough
for the watermark detector to work on; transcription returns one known
answer. What is tested is the layer over the engines, not the engines.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionResult
from voxforge_core.audio.wav import AudioBuffer
from voxforge_core.synthesis import SynthesisService

RATE = 22050


class ToneSynthesis(SynthesisService):
    """Synthesis with the engine replaced by a tone, recording its settings."""

    rendered: list[dict[str, object]]

    def _render(
        self, model_path: Path, text: str, settings: dict[str, object]
    ) -> AudioBuffer:
        self.rendered.append(dict(settings))
        scale = settings.get("length_scale", 1.0)
        seconds = 1.5 * (float(scale) if isinstance(scale, (int, float)) else 1.0)
        time = np.arange(int(seconds * RATE)) / RATE
        harmonics = sum(np.sin(2 * np.pi * 140 * n * time) / n for n in range(1, 20))
        noise = np.random.default_rng(2).normal(0, 0.12, time.size)
        samples = (np.asarray(harmonics) + noise) * (
            0.5 + 0.5 * np.sin(2 * np.pi * 3 * time)
        )
        peak = float(np.max(np.abs(samples))) or 1.0
        return AudioBuffer((samples / peak * 0.6).astype(np.float32), RATE)


class FixedTranscription:
    """Transcription with the engine replaced by one known answer."""

    def __init__(self) -> None:
        """Start with nothing asked."""
        self.requests: list[TranscriptionRequest] = []

    def close(self) -> None:
        """Nothing to stop."""

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        assert request.audio_path.is_file()
        self.requests.append(request)
        words = [
            {"text": " Hello", "start": 0.0, "end": 0.4, "probability": 0.9},
            {"text": " there.", "start": 0.4, "end": 0.9, "probability": 0.9},
        ]
        return TranscriptionResult(
            transcript_id="t1",
            text=" Hello there.",
            language="en",
            language_probability=0.99,
            duration_seconds=1.0,
            segments=[
                {
                    "index": 0,
                    "text": " Hello there.",
                    "start": 0.0,
                    "end": 0.9,
                    "avg_logprob": -0.2,
                    "no_speech_prob": 0.01,
                    "words": words,
                }
            ],
        )


def install_fakes(resources: Any) -> None:
    """Put the fake engines in a running app's resources."""
    synthesis = ToneSynthesis(
        settings=resources.settings,
        db=resources.db,
        models=SimpleNamespace(  # type: ignore[arg-type]
            require=lambda spec: SimpleNamespace(primary_path=Path("m.onnx"))
        ),
        manifest=None,  # type: ignore[arg-type]
        repo_root=resources.repo_root,
    )
    synthesis.rendered = []
    resources.synthesis = synthesis
    resources.transcription = FixedTranscription()
