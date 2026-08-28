"""Dubbing as a resumable, staged job.

The M5 plan describes nine stages. Two exist so far -- ``ingest`` and
``demux`` -- and the ordering principle is already visible in them: the cheap
stage does every check the expensive ones would otherwise discover late.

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
from voxforge_core.jobs.definitions import (
    JobContext,
    JobDefinition,
    StageDefinition,
)
from voxforge_core.media.probe import UnsupportedMedia, validate_for_dubbing
from voxforge_core.media.service import MediaService

__all__ = ["KIND", "definition"]

KIND = "dub"


def _source_path(context: JobContext) -> Path:
    """The file this job was created from."""
    return Path(str(context.request["source_path"]))


def _scratch(context: JobContext, address: str) -> Path:
    """Where this dub's intermediate audio lives.

    Keyed by the source's address rather than the job id, so re-dubbing the
    same file into a second language reuses the demux instead of repeating it.
    That sharing is also the mechanism M6's incremental re-dub is built on.
    """
    return context.data_dir / "jobs" / "dub" / address[:16]


def definition(media: MediaService) -> JobDefinition:
    """A dubbing job backed by ``media``."""

    def ingest(context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        """Describe the input, and refuse it now if it cannot be dubbed.

        Every failure reachable here is one that costs a second to find and
        would otherwise cost the whole pipeline: a missing file, an absent
        ffmpeg, an unreadable container, a video with no audio track.
        """
        source = _source_path(context)
        if not source.is_file():
            raise FileNotFoundError(f"source not found: {source}")

        probe = media.probe(source)
        validate_for_dubbing(probe)

        audio = probe.primary_audio
        if audio is None:  # pragma: no cover - validate_for_dubbing refuses first
            raise UnsupportedMedia(
                "the file has no audio track, so there is nothing to dub",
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

    def demux(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Extract the audio the rest of the pipeline works on.

        The video stream stays where it is. Stage 9 muxes against the original
        file, so copying the picture into scratch would be gigabytes nobody
        reads.
        """
        source = Path(str(previous["source_path"]))
        destination = _scratch(context, _source_address(previous)) / "audio.wav"

        if destination.is_file():
            # A previous job demuxed the same source. Reusing it is the point
            # of addressing the scratch by content rather than by job.
            context.log(f"reusing extracted audio at {destination}")
        else:
            media.demux(source, destination)

        return {**dict(previous), "audio_path": str(destination)}

    def _source_address(previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND,
            stage_name="demux",
            inputs={
                "source_path": previous.get("source_path"),
                "size_bytes": previous.get("size_bytes"),
                "modified_at": previous.get("modified_at"),
            },
        )

    def ingest_address(context: JobContext, _previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND, stage_name="ingest", inputs=dict(context.request)
        )

    def demux_address(_context: JobContext, previous: Mapping[str, Any]) -> str:
        return _source_address(previous)

    return JobDefinition(
        kind=KIND,
        stages=(
            StageDefinition("ingest", ingest, address=ingest_address),
            StageDefinition("demux", demux, address=demux_address),
        ),
    )
