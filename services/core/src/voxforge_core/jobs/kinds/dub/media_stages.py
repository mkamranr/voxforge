"""Stages 1 and 2: ingest and demux.

``ingest`` is deliberately the only stage that can refuse the input. A dub that
fails at the mux because the file had no audio track has spent forty minutes
learning something available in the first second, and spec §2's north star has
no room for that.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.audio_stages import (
    separation_problem,
    wants_separation,
)
from voxforge_core.jobs.kinds.dub.common import (
    KIND,
    DubServices,
    scratch,
    source_address,
    source_language,
    source_path,
)
from voxforge_core.jobs.kinds.dub.mux_stage import watermark_problem
from voxforge_core.jobs.kinds.dub.speaker_stage import (
    diarization_problem,
    wants_diarization,
)
from voxforge_core.jobs.kinds.dub.voice_stages import voice_problem, wants_voice
from voxforge_core.media.probe import UnsupportedMedia, validate_for_dubbing
from voxforge_core.translation.chain import Coverage

__all__ = ["demux", "demux_address", "ingest", "ingest_address"]


def ingest(
    services: DubServices, context: JobContext, _previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Describe the input, and refuse it now if it cannot be dubbed.

    Every failure reachable here is one that costs a second to find and
    would otherwise cost the whole pipeline: a missing file, an absent
    ffmpeg, an unreadable container, a video with no audio track, a target
    language no installed translation model produces, separation asked for
    with no separator running, a voice that cannot speak the target.
    """
    source = source_path(context)
    if not source.is_file():
        raise FileNotFoundError(f"source not found: {source}")

    probe = services.media.probe(source)
    validate_for_dubbing(probe)

    # A direction nothing installed can translate is knowable now, and would
    # otherwise surface at stage 6 after the transcription. Widened to object
    # first: mypy treats the two protocols as disjoint and would call the check
    # unreachable, which it is not.
    translator: object = services.translator
    if isinstance(translator, Coverage):
        problem = translator.covers(
            source_language(context), str(context.request["target_language"])
        )
        if problem is not None:
            raise LookupError(problem)

    if wants_separation(context):
        problem = separation_problem(services)
        if problem is not None:
            raise LookupError(problem)

    # Raises on a malformed count, which is the point: refused in the first
    # second, not guessed at.
    if wants_diarization(context):
        problem = diarization_problem(services)
        if problem is not None:
            raise LookupError(problem)

    if wants_voice(context):
        problem = voice_problem(services, context)
        if problem is not None:
            raise LookupError(problem)
        problem = watermark_problem(context)
        if problem is not None:
            raise ValueError(problem)

    audio = probe.primary_audio
    if audio is None:  # pragma: no cover - validate_for_dubbing refuses first
        raise UnsupportedMedia(
            "the file has no audio track, so there is nothing to dub"
        )

    stat = source.stat()
    context.log(
        f"{probe.duration_s:.1f}s, "
        f"{'video' if probe.has_video else 'audio only'}, "
        f"dubbing stream {audio.index} ({audio.codec})"
    )
    return {
        "source_path": str(source),
        "duration_seconds": probe.duration_s,
        "has_video": probe.has_video,
        "audio_index": audio.index,
        "audio_codec": audio.codec,
        "audio_sample_rate_hz": audio.sample_rate_hz,
        "audio_channels": audio.channels,
        # Size and mtime rather than a content hash, for the reason
        # transcribe.py gives: hashing a two-hour film to decide whether to
        # re-extract its audio is more work than the extraction.
        "size_bytes": stat.st_size,
        "modified_at": stat.st_mtime,
    }


def demux(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Extract the audio the rest of the pipeline works on.

    The video stream stays where it is. Stage 9 muxes against the original
    file, so copying the picture into scratch would be gigabytes nobody reads.
    """
    source = Path(str(previous["source_path"]))
    destination = scratch(context, source_address(previous)) / "audio.wav"

    if destination.is_file():
        # A previous job demuxed the same source. Reusing it is the point of
        # addressing the scratch by content rather than by job.
        context.log(f"reusing extracted audio at {destination}")
    else:
        services.media.demux(source, destination)

    return {**dict(previous), "audio_path": str(destination)}


def ingest_address(
    _services: DubServices, context: JobContext, _previous: Mapping[str, Any]
) -> str:
    """Stage 1's address: the whole request."""
    return stage_address(
        job_kind=KIND, stage_name="ingest", inputs=dict(context.request)
    )


def demux_address(
    _services: DubServices, _context: JobContext, previous: Mapping[str, Any]
) -> str:
    """Stage 2's address: the source file's identity."""
    return source_address(previous)
