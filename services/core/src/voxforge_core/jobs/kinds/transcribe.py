"""Transcription as a multi-stage job.

Three stages with genuinely different costs and failure modes, which is what
makes resume worth anything here: probing is instant, transcription is minutes,
and cleanup is cheap but is the part a user re-runs after changing their
replacement list. A single-stage job would re-transcribe an hour of audio to
apply a spelling correction.

Only the rules pass runs here. The endpoint pass can send text off the machine,
and ADR-014 is explicit that this must be an separate, deliberate act rather
than something a background job does on the user's behalf.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionService
from voxforge_core.cleanup.rules import apply_rules
from voxforge_core.cleanup.settings import load_settings
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Transcript
from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import (
    JobContext,
    JobDefinition,
    StageDefinition,
)

__all__ = ["KIND", "definition"]

KIND = "transcribe"


def _audio_path(context: JobContext) -> Path:
    return Path(str(context.request["audio_path"]))


def definition(service: TranscriptionService) -> JobDefinition:
    """A transcription job backed by ``service``."""

    def probe(context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        """Check the audio is there and describe it well enough to address it.

        Size and modification time rather than a content hash. Hashing an hour
        of audio to decide whether to re-transcribe it is minutes of work to
        avoid minutes of work, and the pair catches every realistic edit. A
        file replaced with one of identical size in the same second would be
        missed; that is the stated cost, not an oversight.
        """
        audio = _audio_path(context)
        if not audio.is_file():
            raise FileNotFoundError(f"audio not found: {audio}")

        stat = audio.stat()
        return {
            "audio_path": str(audio),
            "size_bytes": stat.st_size,
            "modified_ns": stat.st_mtime_ns,
        }

    def transcribe(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Run the engine. The expensive stage, and the one worth resuming past."""
        context.check_cancelled()
        request = TranscriptionRequest(
            audio_path=Path(str(previous["audio_path"])),
            model_key=str(context.request.get("model_key", "base")),
            language=(
                str(context.request["language"])
                if context.request.get("language")
                else None
            ),
            word_timestamps=bool(context.request.get("word_timestamps", True)),
            vad=bool(context.request.get("vad", True)),
            label=(
                str(context.request["label"]) if context.request.get("label") else None
            ),
        )
        result = service.transcribe(request)

        if result.transcript_id is None:
            # Silence in, nothing out. A recording with no speech has been
            # transcribed correctly and the answer is that it is empty -- so
            # this is recorded as a result, not raised as a failure.
            context.log("no speech was found in this audio", level="warning")
            return {**previous, "transcript_id": None, "text": ""}

        context.log(
            f"{len(result.segments)} segment(s), "
            f"{result.duration_seconds:.1f}s of audio"
        )
        return {
            **previous,
            "transcript_id": result.transcript_id,
            "text": result.text,
            "language": result.language,
            "duration_seconds": result.duration_seconds,
            "segment_count": len(result.segments),
            "suspect_segments": result.suspect_segments,
        }

    def cleanup(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Apply the local rules pass, keeping the original alongside."""
        transcript_id = previous.get("transcript_id")
        if not transcript_id:
            return {**previous, "cleanup_applied": None}

        rules = load_settings(context.data_dir).to_rules()
        with session_scope(service.db) as session:
            stored = session.get(Transcript, str(transcript_id))
            if stored is None:
                # Deleted between stages. Not this job's problem to resurrect.
                return {**previous, "cleanup_applied": None}

            outcome = apply_rules(stored.text, rules)
            if not outcome.changed:
                return {**previous, "cleanup_applied": None}

            # Never overwrites `text`. ADR-014 requires that cleanup cannot
            # lose the original, which is why this is a separate column.
            stored.cleaned_text = outcome.text
            stored.cleanup_applied = "rules"
            changes = outcome.changes

        context.log(f"cleanup made {changes} change(s)")
        return {**previous, "cleanup_applied": "rules", "cleanup_changes": changes}

    def probe_address(context: JobContext, _previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND,
            stage_name="probe",
            inputs={"path": str(_audio_path(context))},
        )

    def transcribe_address(context: JobContext, previous: Mapping[str, Any]) -> str:
        # The file's identity *and* every engine setting that changes the
        # output. Leaving the model key out would let a resume reuse a
        # transcript produced by a different model.
        return stage_address(
            job_kind=KIND,
            stage_name="transcribe",
            inputs={
                "audio": dict(previous),
                "model_key": context.request.get("model_key", "base"),
                "language": context.request.get("language"),
                "word_timestamps": context.request.get("word_timestamps", True),
                "vad": context.request.get("vad", True),
            },
        )

    return JobDefinition(
        kind=KIND,
        stages=(
            StageDefinition("probe", probe, address=probe_address),
            StageDefinition("transcribe", transcribe, address=transcribe_address),
            # No address on cleanup: the rules live in a settings file this
            # job does not read until it runs, so an address computed from the
            # request would claim a match after the user had changed them.
            # Cleanup is cheap; always running it is the honest choice.
            StageDefinition("cleanup", cleanup),
        ),
    )
