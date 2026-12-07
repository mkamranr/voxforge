"""Speaker diarization, wrapped so the worker loop stays about the protocol.

The same split as the Whisper and Piper engines: nothing here knows about JSON
or stdin, so the logic worth testing is not behind the transport.

sherpa-onnx does the work in three parts: pyannote's segmentation model finds
who-is-speaking-locally in sliding windows, an embedding model turns each
local speaker into a vector, and fast clustering groups the vectors into
speakers across the whole file (ADR-025).
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

__all__ = ["Diarization", "DiarizeEngine", "Turn"]

#: The rate both model families were trained at. Callers resample; the engine
#: refuses rather than resampling, because a silent resample here would hide a
#: wasted conversion upstream.
SAMPLE_RATE = 16_000


@dataclass(frozen=True, slots=True)
class Turn:
    """A stretch of time attributed to one speaker."""

    start: float
    end: float
    #: Zero-based cluster index, in sherpa-onnx's order. Labelling for people
    #: (``speaker-1`` by first appearance) is the backend's job, not ours.
    speaker: int


@dataclass(frozen=True, slots=True)
class Diarization:
    """Who spoke when, across a whole file."""

    duration_seconds: float
    turns: list[Turn]

    @property
    def speakers(self) -> int:
        """How many distinct speakers were found."""
        return len({turn.speaker for turn in self.turns})


@dataclass(frozen=True, slots=True)
class _Loaded:
    segmentation: Path
    embedding: Path
    threads: int
    window_shift: float


class DiarizeEngine:
    """A diarizer with its two models chosen.

    sherpa-onnx fixes the clustering settings at construction, so the pipeline
    is rebuilt per request whenever they change. That costs the model load
    (about 0.3 s for both models on dev-win), which is small next to a file's
    worth of embedding, and is skipped when the settings repeat.
    """

    def __init__(self) -> None:
        """Create an engine with no models chosen."""
        self._loaded: _Loaded | None = None
        self._pipeline: Any = None
        self._clustering: tuple[int, float] | None = None

    @property
    def loaded(self) -> bool:
        """Whether models are chosen."""
        return self._loaded is not None

    def load(
        self,
        segmentation: Path,
        embedding: Path,
        *,
        threads: int = 4,
        window_shift: float = 0.1,
    ) -> None:
        """Choose the two models. Building the pipeline waits for a request.

        ``window_shift`` is the segmentation window's step as a fraction of its
        10 s length. Smaller is finer and proportionally slower.
        """
        for path in (segmentation, embedding):
            if not path.is_file():
                raise FileNotFoundError(f"model not found: {path}")
        chosen = _Loaded(segmentation, embedding, threads, window_shift)
        if chosen != self._loaded:
            self._loaded = chosen
            self._pipeline = None
            self._clustering = None

    def unload(self) -> None:
        """Drop the models and their memory."""
        self._loaded = None
        self._pipeline = None
        self._clustering = None

    def diarize(
        self,
        audio_path: Path,
        *,
        speakers: int | None = None,
        threshold: float = 0.5,
        min_duration_on: float = 0.3,
        min_duration_off: float = 0.5,
    ) -> Diarization:
        """Find the speakers in a 16 kHz mono 16-bit WAV.

        Args:
            audio_path: The file. Other formats are refused, not converted.
            speakers: The exact count when the user knows it. Otherwise the
                count comes from ``threshold``.
            threshold: Clustering distance below which two local speakers are
                the same person. Lower splits more.
            min_duration_on: Shorter speech is dropped as noise.
            min_duration_off: Shorter gaps within one speaker are bridged.
        """
        samples = read_wav(audio_path)
        pipeline = self._build(speakers, threshold, min_duration_on, min_duration_off)
        result = pipeline.process(samples).sort_by_start_time()
        turns = [Turn(float(r.start), float(r.end), int(r.speaker)) for r in result]
        return Diarization(len(samples) / SAMPLE_RATE, turns)

    def _build(
        self, speakers: int | None, threshold: float, on: float, off: float
    ) -> Any:
        if self._loaded is None:
            raise RuntimeError("no models loaded")
        clustering = (speakers if speakers and speakers > 0 else -1, threshold)
        if self._pipeline is not None and self._clustering == clustering:
            return self._pipeline

        # Imported here so a broken native library surfaces as a request
        # failure with a real message, not an import error before the worker
        # can speak the protocol at all (as the Whisper engine does).
        import sherpa_onnx as so

        loaded = self._loaded
        config = so.OfflineSpeakerDiarizationConfig(
            segmentation=so.OfflineSpeakerSegmentationModelConfig(
                pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(loaded.segmentation),
                    window_shift_ratio=loaded.window_shift,
                ),
                num_threads=loaded.threads,
            ),
            embedding=so.SpeakerEmbeddingExtractorConfig(
                model=str(loaded.embedding), num_threads=loaded.threads
            ),
            clustering=so.FastClusteringConfig(
                num_clusters=clustering[0], threshold=clustering[1]
            ),
            min_duration_on=on,
            min_duration_off=off,
        )
        if not config.validate():
            raise ValueError("sherpa-onnx rejected the diarization config")
        pipeline = so.OfflineSpeakerDiarization(config)
        if pipeline.sample_rate != SAMPLE_RATE:  # pragma: no cover - model contract
            raise ValueError(f"model expects {pipeline.sample_rate} Hz")
        self._pipeline = pipeline
        self._clustering = clustering
        return pipeline


def read_wav(path: Path) -> np.ndarray:
    """Read 16 kHz mono 16-bit PCM as float32 in [-1, 1)."""
    if not path.is_file():
        raise FileNotFoundError(f"audio not found: {path}")
    with wave.open(str(path), "rb") as handle:
        shape = (handle.getframerate(), handle.getnchannels(), handle.getsampwidth())
        if shape != (SAMPLE_RATE, 1, 2):
            rate, channels, width = shape
            raise ValueError(
                f"expected 16 kHz mono 16-bit WAV, got {rate} Hz, "
                f"{channels} channel(s), {width * 8}-bit"
            )
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
