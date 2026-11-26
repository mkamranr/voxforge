"""Speech recognition: transcription and streaming partials."""

from voxforge_core.asr.dictation import (
    DictationSession,
    DictationTuning,
    pcm16_to_float32,
)
from voxforge_core.asr.partials import PartialAssembler, PartialUpdate
from voxforge_core.asr.subtitles import (
    Cue,
    cues_from_segments,
    render_srt,
    render_vtt,
    to_srt,
    to_vtt,
)
from voxforge_core.asr.transcription import (
    TranscriptionRequest,
    TranscriptionResult,
    TranscriptionService,
    looks_hallucinated,
)

__all__ = [
    "Cue",
    "DictationSession",
    "DictationTuning",
    "PartialAssembler",
    "PartialUpdate",
    "TranscriptionRequest",
    "TranscriptionResult",
    "TranscriptionService",
    "cues_from_segments",
    "looks_hallucinated",
    "pcm16_to_float32",
    "render_srt",
    "render_vtt",
    "to_srt",
    "to_vtt",
]
