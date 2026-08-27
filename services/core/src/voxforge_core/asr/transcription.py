"""Transcribing audio into a stored transcript.

The counterpart to ``voxforge_core.synthesis``: same engine-supervisor pattern,
same content addressing, and the same rule that nothing is written to the
database that a later reader cannot trust.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.config import Settings
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Transcript
from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import Method
from voxforge_core.engines.supervisor import EngineProcess
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager

__all__ = [
    "HALLUCINATION_NO_SPEECH_THRESHOLD",
    "TranscriptionRequest",
    "TranscriptionResult",
    "TranscriptionService",
    "looks_hallucinated",
]

#: Whisper reports, per segment, how likely it thinks the audio was silence.
#: A segment with text and a high value is the classic hallucination signature:
#: a confident, plausible sentence over a fan or a pause. The threshold comes
#: from the value faster-whisper itself uses to drop segments.
HALLUCINATION_NO_SPEECH_THRESHOLD = 0.6

#: Average log-probability below this indicates the model was guessing.
HALLUCINATION_LOGPROB_THRESHOLD = -1.0


def _as_float(value: object, default: float = 0.0) -> float:
    """Coerce an untyped JSON value to a float.

    Engine responses arrive as parsed JSON, so every field is ``object`` as far
    as the type checker is concerned. Coercing in one place beats scattering
    casts, and returning a default beats raising on a field an older engine
    build might not send.
    """
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def looks_hallucinated(segment: dict[str, object]) -> bool:
    """Whether a segment shows the signature of a hallucination.

    Flagged rather than deleted. Whisper's failure mode here is producing
    fluent text over non-speech, and a caller silently dropping segments would
    lose real quiet speech along with it. Marking is honest; deleting is a
    guess made on the user's behalf.
    """
    no_speech = _as_float(segment.get("no_speech_prob"))
    logprob = _as_float(segment.get("avg_logprob"))
    return (
        no_speech > HALLUCINATION_NO_SPEECH_THRESHOLD
        or logprob < HALLUCINATION_LOGPROB_THRESHOLD
    )


@dataclass(frozen=True, slots=True)
class TranscriptionRequest:
    """One transcription job."""

    audio_path: Path
    model_key: str = "base"
    #: BCP-47 tag to force, or None to detect.
    language: str | None = None
    word_timestamps: bool = True
    #: Voice-activity filtering. On by default; see ADR-012.
    vad: bool = True
    #: Store the result. False for dictation, where the audio is transient.
    persist: bool = True
    label: str | None = None


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """A finished transcription."""

    transcript_id: str | None
    text: str
    language: str
    language_probability: float
    duration_seconds: float
    segments: list[dict[str, object]]

    @property
    def suspect_segments(self) -> list[int]:
        """Indices of segments that look hallucinated."""
        return [
            int(_as_float(segment.get("index"), float(position)))
            for position, segment in enumerate(self.segments)
            if looks_hallucinated(segment)
        ]


class TranscriptionService:
    """Runs the ASR engine and records what it produced."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: DbEngine,
        models: ModelManager,
        manifest: EngineManifest,
        repo_root: Path,
    ) -> None:
        """Wire the collaborators. The engine process starts lazily."""
        self.settings = settings
        self.db = db
        self.models = models
        self.manifest = manifest
        self.repo_root = repo_root
        self._process: EngineProcess | None = None

    def _engine(self) -> EngineProcess:
        if self._process is None:
            self._process = EngineProcess(self.manifest, repo_root=self.repo_root)
        if not self._process.running:
            self._process.start()
        return self._process

    def close(self) -> None:
        """Stop the engine, if one was started."""
        if self._process is not None:
            self._process.stop()
            self._process = None

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        """Transcribe a file, optionally storing the result."""
        if not request.audio_path.is_file():
            raise FileNotFoundError(f"audio not found: {request.audio_path}")

        spec = find_model(self.manifest.id, request.model_key)
        if spec is None:
            raise LookupError(
                f"model {request.model_key} is not in the catalog for "
                f"engine {self.manifest.id}"
            )
        installed = self.models.require(spec)

        engine = self._engine()
        engine.call(Method.LOAD, {"model_dir": str(installed.directory)})

        response = engine.call(
            Method.TRANSCRIBE,
            {
                "audio_path": str(request.audio_path),
                "language": request.language,
                "word_timestamps": request.word_timestamps,
                "vad": request.vad,
            },
            # Transcription is slower than synthesis and scales with the
            # recording: a ten-minute file at RTF 0.17 is nearly two minutes.
            # The default supervisor timeout would fire long before that.
            timeout=1800.0,
        )
        if response.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not transcribe: "
                f"{response.error_code}: {response.error_message}"
            )

        result = response.result
        raw_segments = result.get("segments")
        segments: list[dict[str, object]] = (
            [item for item in raw_segments if isinstance(item, dict)]
            if isinstance(raw_segments, list)
            else []
        )
        text = str(result.get("text", "")).strip()
        duration = _as_float(result.get("duration_seconds"))

        transcript_id: str | None = None
        # A transcript with no text is a failed run, and the table refuses one.
        # Silence in, nothing out -- which is the correct answer, not an error.
        if request.persist and text and duration > 0:
            transcript_id = self._store(request, installed.key, result, segments, text)

        return TranscriptionResult(
            transcript_id=transcript_id,
            text=text,
            language=str(result.get("language", "")),
            language_probability=_as_float(result.get("language_probability")),
            duration_seconds=duration,
            segments=segments,
        )

    def _store(
        self,
        request: TranscriptionRequest,
        model_key: str,
        result: dict[str, object],
        segments: list[dict[str, object]],
        text: str,
    ) -> str:
        record = Transcript(
            source_path=str(request.audio_path),
            source_label=request.label or request.audio_path.name,
            engine_id=self.manifest.id,
            model_key=model_key,
            language=str(result.get("language", "")),
            language_probability=_as_float(result.get("language_probability")),
            duration_seconds=_as_float(result.get("duration_seconds")),
            text=text,
            segments_json=json.dumps(segments, ensure_ascii=False),
        )
        with session_scope(self.db) as session:
            session.add(record)
            session.flush()
            return record.id

    def recent(self, limit: int = 50) -> list[Transcript]:
        """Most recent transcripts first."""
        with session_scope(self.db) as session:
            rows = list(
                session.scalars(
                    select(Transcript)
                    .order_by(Transcript.created_at.desc())
                    .limit(limit)
                )
            )
            for row in rows:
                session.expunge(row)
            return rows
