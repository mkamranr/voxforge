"""Stage 3: separate the voice from the bed, when asked to.

Off by default (ADR-020's amendment). When off, the stage records that and
passes through, and transcription runs on the full mix as before. When on, it
extracts the source again at the model's rate in stereo -- the 16 kHz mono
WAV from stage 2 is what ASR wants and would ruin the bed -- separates it, and
resamples the vocals stem down for transcription.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import (
    KIND,
    DubServices,
    scratch,
    source_address,
)
from voxforge_core.separation.service import (
    SEPARATION_CHANNELS,
    SEPARATION_MODEL,
    SEPARATION_SAMPLE_RATE_HZ,
)

__all__ = ["separate", "separate_address", "separation_problem", "wants_separation"]


def wants_separation(context: JobContext) -> bool:
    """Whether this dub asked for separation."""
    return bool(context.request.get("separate"))


def separation_problem(services: DubServices) -> str | None:
    """Why a dub that asked for separation cannot have it, or None."""
    if services.separator is None:
        return (
            "separation was requested, but no separation engine is available "
            "here. Dub without it, or run the stack with the separation profile."
        )
    return services.separator.problem()


def separate(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Write the vocals and bed stems, or record that separation is off."""
    if not wants_separation(context):
        context.log(
            "separation is off: the dub will replace the whole original audio "
            "track, music and effects included"
        )
        return {**dict(previous), "separated": False}

    separator = services.separator
    if separator is None:  # pragma: no cover - ingest refuses first
        raise LookupError(separation_problem(services))

    work = scratch(context, source_address(previous)) / SEPARATION_MODEL
    mixture = work / "mix.wav"
    vocals = work / "vocals.wav"
    bed = work / "bed.wav"
    for_asr = work / "vocals-asr.wav"

    if vocals.is_file() and bed.is_file():
        # Another dub of the same file separated it already. Stems are the
        # most expensive artefact in the pipeline, which is why the scratch
        # is addressed by content.
        context.log(f"reusing separated stems in {work}")
    else:
        services.media.demux(
            Path(str(previous["source_path"])),
            mixture,
            sample_rate_hz=SEPARATION_SAMPLE_RATE_HZ,
            channels=SEPARATION_CHANNELS,
        )
        separator.separate(
            mixture,
            vocals,
            bed,
            duration_s=float(previous.get("duration_seconds") or 0.0),
        )
        # Twice the size of the 16 kHz copy and never read again.
        mixture.unlink(missing_ok=True)

    if not for_asr.is_file():
        services.media.demux(vocals, for_asr)

    return {
        **dict(previous),
        "separated": True,
        "vocals_path": str(vocals),
        "bed_path": str(bed),
        "asr_audio_path": str(for_asr),
    }


def separate_address(
    _services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> str:
    """Stage 3's address: the source, the model, and whether it ran at all."""
    return stage_address(
        job_kind=KIND,
        stage_name="separate",
        inputs={
            "source": source_address(previous),
            "model": SEPARATION_MODEL,
            "separate": wants_separation(context),
        },
    )
