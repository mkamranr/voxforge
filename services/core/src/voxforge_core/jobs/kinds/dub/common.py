"""What every dub stage shares: the services bundle, scratch layout, and keys."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine

from voxforge_core.asr.transcription import TranscriptionService
from voxforge_core.diarization.service import DiarizationService
from voxforge_core.dubbing.subtitles import SubtitleRules
from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.media.service import MediaService
from voxforge_core.separation.service import SeparationService
from voxforge_core.synthesis import SynthesisService
from voxforge_core.translation.chain import Reviewer, Translator

__all__ = [
    "KIND",
    "RULES",
    "SOLE_SPEAKER",
    "DubServices",
    "current_reviewer",
    "scratch",
    "source_address",
    "source_language",
    "source_path",
]

KIND = "dub"

#: The speaker of every line when the dub is one speaker, or when diarization
#: found nobody (ADR-020 put the field in place from M6; M8 fills it).
SOLE_SPEAKER = "speaker-1"

#: The subtitle rules this pipeline enforces. Per-project rules are M7.
RULES = SubtitleRules()


@dataclass(frozen=True, slots=True)
class DubServices:
    """What a dub job needs to run.

    A bundle rather than five positional arguments: the list grew once per
    stage, and each growth touched every call site and every test.
    """

    media: MediaService
    #: None where no ASR engine is available. Only the ``dub`` job's
    #: stage 4 needs it, and the worker registers ``dub`` only with one;
    #: ``redub`` and ``export`` never transcribe.
    transcription: TranscriptionService | None
    db: DbEngine
    #: None when no MT engine is installed here. The translate stage reports
    #: that as a setup problem rather than failing with a traceback.
    translator: Translator | None = None
    #: The optional endpoint behind ADR-019's reflect/adapt chain.
    reviewer: Reviewer | None = None
    #: Asked for the reviewer each time a translate stage runs, so a changed
    #: endpoint setting applies to the next dub without restarting the worker.
    #: Used only when ``reviewer`` is None.
    reviewer_source: Callable[[], Reviewer | None] | None = None
    #: None when no separator engine is available here. Only consulted for a
    #: dub that asks to separate, and then refused at stage 1 if missing.
    separator: SeparationService | None = None
    #: None when no diarizer engine is available here. Consulted for every dub
    #: that does not say it has one speaker, and refused at stage 1 if missing.
    diarizer: DiarizationService | None = None
    #: None when no TTS engine is available here. Only consulted for a dub
    #: that names a voice, and then refused at stage 1 if missing.
    synthesis: SynthesisService | None = None


def current_reviewer(services: DubServices) -> Reviewer | None:
    """The reviewer to use now: the fixed one, else whatever the source says."""
    if services.reviewer is not None:
        return services.reviewer
    return services.reviewer_source() if services.reviewer_source else None


def source_path(context: JobContext) -> Path:
    """The file this job was created from."""
    return Path(str(context.request["source_path"]))


def scratch(context: JobContext, address: str) -> Path:
    """Where this dub's intermediate audio lives.

    Keyed by the source's address rather than the job id, so re-dubbing the
    same file into a second language reuses the demux instead of repeating it.
    That sharing is also the mechanism M7's incremental re-dub is built on.
    """
    return context.data_dir / "jobs" / "dub" / address[:16]


def source_language(context: JobContext) -> str | None:
    """The language to force, or ``None`` to let the engine detect it."""
    forced = context.request.get("source_language")
    return str(forced) if forced else None


def source_address(previous: Mapping[str, Any]) -> str:
    """The source file's identity, as stage 1 recorded it."""
    return stage_address(
        job_kind=KIND,
        stage_name="demux",
        inputs={
            "source_path": previous.get("source_path"),
            "size_bytes": previous.get("size_bytes"),
            "modified_at": previous.get("modified_at"),
        },
    )
