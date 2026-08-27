"""Whisper transcription, wrapped so the worker loop stays about the protocol.

Nothing here knows about JSON or stdin, for the same reason as the Piper
engine: the transport is the awkward part to test, and keeping it separate
means the interesting logic is not behind it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["Segment", "Transcription", "WhisperEngine", "Word"]


@dataclass(frozen=True, slots=True)
class Word:
    """One word with its timing."""

    text: str
    start: float
    end: float
    probability: float


@dataclass(frozen=True, slots=True)
class Segment:
    """A contiguous run of speech."""

    index: int
    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)
    #: Average log-probability over the segment. Useful as a confidence proxy;
    #: strongly negative values often accompany hallucinated text.
    avg_logprob: float = 0.0
    #: Proportion of the segment the model believes is silence. High values on
    #: a segment with text are the classic hallucination signature.
    no_speech_prob: float = 0.0


@dataclass(frozen=True, slots=True)
class Transcription:
    """A whole transcription."""

    language: str
    language_probability: float
    duration_seconds: float
    segments: list[Segment]

    @property
    def text(self) -> str:
        """The full transcript as one string."""
        return " ".join(segment.text.strip() for segment in self.segments).strip()


class WhisperEngine:
    """A loaded Whisper model.

    Kept warm between requests: loading `base` costs about a second on a 2016
    Intel CPU, which is small but not free when dictation sends a request every
    couple of seconds.
    """

    def __init__(self) -> None:
        """Create an engine with no model loaded."""
        self._model: Any = None
        self._model_dir: Path | None = None
        self._compute_type = "int8"

    @property
    def loaded(self) -> bool:
        """Whether a model is in memory."""
        return self._model is not None

    @property
    def model_dir(self) -> Path | None:
        """Directory of the loaded model, or ``None``."""
        return self._model_dir

    def load(self, model_dir: Path, *, compute_type: str = "int8") -> str:
        """Load a converted CTranslate2 model directory.

        Reloading the same directory with the same compute type is a no-op, so
        a defensive `load` before every transcription costs nothing.
        """
        if (
            self._model is not None
            and self._model_dir == model_dir
            and self._compute_type == compute_type
        ):
            return str(model_dir)

        if not model_dir.is_dir():
            raise FileNotFoundError(f"model directory not found: {model_dir}")

        # Imported here rather than at module scope so a broken CTranslate2
        # surfaces as a `load` failure with a real message, instead of an
        # import error before the worker can speak the protocol at all.
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            str(model_dir), device="cpu", compute_type=compute_type
        )
        self._model_dir = model_dir
        self._compute_type = compute_type
        return str(model_dir)

    def unload(self) -> None:
        """Drop the model and its memory."""
        self._model = None
        self._model_dir = None

    def transcribe(
        self,
        audio_path: Path,
        *,
        language: str | None = None,
        word_timestamps: bool = True,
        beam_size: int = 1,
        vad: bool = True,
    ) -> Transcription:
        """Transcribe a WAV file.

        Args:
            audio_path: 16-bit WAV. faster-whisper reads it without ffmpeg.
            language: Forced language, or None to detect.
            word_timestamps: Per-word timings. Costs roughly 10% more time.
            beam_size: 1 is greedy. Measured no better than 5 on clean speech
                and materially faster, so it is the default.
            vad: Voice-activity filtering. On by default because Whisper
                hallucinates confident sentences over silence, and filtering
                non-speech regions is the cheapest available mitigation. It
                reduces the problem; it does not remove it.
        """
        if self._model is None:
            raise RuntimeError("no model loaded")
        if not audio_path.is_file():
            raise FileNotFoundError(f"audio not found: {audio_path}")

        raw_segments, info = self._model.transcribe(
            str(audio_path),
            language=language,
            beam_size=beam_size,
            word_timestamps=word_timestamps,
            vad_filter=vad,
        )

        segments: list[Segment] = []
        for index, raw in enumerate(raw_segments):
            words = [
                Word(
                    text=word.word,
                    start=float(word.start),
                    end=float(word.end),
                    probability=float(getattr(word, "probability", 0.0)),
                )
                for word in (raw.words or [])
            ]
            segments.append(
                Segment(
                    index=index,
                    text=raw.text,
                    start=float(raw.start),
                    end=float(raw.end),
                    words=words,
                    avg_logprob=float(getattr(raw, "avg_logprob", 0.0)),
                    no_speech_prob=float(getattr(raw, "no_speech_prob", 0.0)),
                )
            )

        return Transcription(
            language=str(info.language),
            language_probability=float(info.language_probability),
            duration_seconds=float(info.duration),
            segments=segments,
        )
