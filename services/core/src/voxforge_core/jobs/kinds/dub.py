"""Dubbing as a resumable, staged job.

The M5 plan describes nine stages. Four exist so far -- ``ingest``, ``demux``,
``transcribe`` and ``segment`` -- and the ordering principle is visible in
them: the cheap stage does every check the expensive ones would otherwise
discover late.

``ingest`` is deliberately the only stage that can refuse the input. A dub that
fails at the mux because the file had no audio track has spent forty minutes
learning something available in the first second, and spec §2's north star has
no room for that.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine

from voxforge_core.addressing import content_address
from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionService
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import Dub, DubSegment
from voxforge_core.dubbing.segmentation import segment_words
from voxforge_core.dubbing.subtitles import SubtitleRules, TimedText, lint, wrap_lines
from voxforge_core.dubbing.transcript import words_from_segments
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

#: Every segment is attributed to one speaker until M6 adds diarization.
#: ADR-019 requires the field to exist from M5 so M6 migrates no projects.
SOLE_SPEAKER = "speaker-1"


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


def _source_language(context: JobContext) -> str | None:
    """The language to force, or ``None`` to let the engine detect it."""
    forced = context.request.get("source_language")
    return str(forced) if forced else None


def _segment_address(text: str, target_language: str) -> str:
    """What identifies one translated line.

    Source text and target language only -- deliberately not the segment's
    index. An address that moved when segments shifted would defeat the reuse
    it exists for, and keying on the source text alone is also exactly the
    translation memory spec §3 asks for: the same line said twice translates
    once.
    """
    return content_address(text=text, engine_id=KIND, engine_voice_id=target_language)


def definition(
    media: MediaService, transcription: TranscriptionService, db: DbEngine
) -> JobDefinition:
    """A dubbing job backed by ``media``, ``transcription``, and ``db``."""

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

    def transcribe(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Transcribe the extracted audio, with per-word timings.

        Not persisted to the transcript library. A dub's transcript is an
        intermediate this job owns, and filing one row per dub in a library
        meant for transcriptions the user asked for would be clutter.
        """
        result = transcription.transcribe(
            TranscriptionRequest(
                audio_path=Path(str(previous["audio_path"])),
                language=_source_language(context),
                # Segment boundaries are chosen from word timings. Without
                # them the next stage falls back to whole-utterance
                # granularity, which is far coarser than a dub can use.
                word_timestamps=True,
                persist=False,
            )
        )
        context.log(
            f"{len(result.segments)} transcript segment(s), language {result.language}"
        )
        return {
            **dict(previous),
            "asr_segments": result.segments,
            "source_language": result.language,
        }

    def segment(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Group the transcript into subtitle segments and lint them.

        Linting happens against the *wrapped* text, because line count and
        line length are properties of what will be displayed rather than of
        the sentence. It runs again after translation, since a segment can be
        compliant in its source language and not in its target.
        """
        rules = SubtitleRules()
        words = words_from_segments(previous.get("asr_segments", []))
        timed = segment_words(words, rules)

        if not timed:
            # Unlike M3, silence is a failure rather than a result. An empty
            # transcript is a correct transcription; an empty dub is the
            # original file back, which is not a dub.
            raise ValueError(
                "no speech was found in this file, so there is nothing to dub",
            )

        rows: list[dict[str, Any]] = []
        for index, piece in enumerate(timed):
            lines = wrap_lines(piece.text, rules)
            displayed = TimedText("\n".join(lines), piece.start_s, piece.end_s)
            rows.append(
                {
                    "index": index,
                    "start_s": piece.start_s,
                    "end_s": piece.end_s,
                    "text": piece.text,
                    "lines": lines,
                    "speaker": SOLE_SPEAKER,
                    "violations": [
                        {"code": str(v.code), "detail": v.detail}
                        for v in lint(displayed, rules)
                    ],
                }
            )

        dub_id = context.request.get("dub_id")
        if dub_id:
            _persist(
                str(dub_id),
                rows,
                str(context.request["target_language"]),
                previous.get("source_language"),
            )

        context.log(f"{len(rows)} subtitle segment(s)")
        # The raw ASR payload has served its purpose and is large. Carrying it
        # into the job result would store a second copy of every transcript.
        carried = {k: v for k, v in previous.items() if k != "asr_segments"}
        return {**carried, "segments": rows}

    def _persist(
        dub_id: str,
        rows: list[dict[str, Any]],
        target_language: str,
        source_language: Any,
    ) -> None:
        """Write the segments into the dubbing schema.

        Replaces rather than appends. A resumed job re-enters this stage, and
        appending would double every segment on the second run -- which the
        unique index constraint would catch, but as a crash rather than as the
        no-op it should be.
        """
        with session_scope(db) as session:
            project = session.get(Dub, dub_id)
            if project is None:
                # The job outlived its project. Not an error worth failing a
                # finished pipeline over; the result still holds the segments.
                return

            session.query(DubSegment).filter(DubSegment.dub_id == dub_id).delete(
                synchronize_session=False
            )

            if source_language:
                project.source_language = str(source_language)

            session.add_all(
                DubSegment(
                    dub_id=dub_id,
                    index=int(row["index"]),
                    start_seconds=float(row["start_s"]),
                    end_seconds=float(row["end_s"]),
                    source_text=str(row["text"]),
                    speaker=str(row["speaker"]),
                    content_address=_segment_address(str(row["text"]), target_language),
                )
                for row in rows
            )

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

    def transcribe_address(context: JobContext, previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND,
            stage_name="transcribe",
            inputs={
                "audio_path": previous.get("audio_path"),
                "language": _source_language(context),
            },
        )

    def segment_address(_context: JobContext, previous: Mapping[str, Any]) -> str:
        segments = previous.get("asr_segments", [])
        return stage_address(
            job_kind=KIND,
            stage_name="segment",
            inputs={
                "text": " ".join(str(s.get("text", "")) for s in segments),
                "language": previous.get("source_language"),
            },
        )

    return JobDefinition(
        kind=KIND,
        stages=(
            StageDefinition("ingest", ingest, address=ingest_address),
            StageDefinition("demux", demux, address=demux_address),
            StageDefinition("transcribe", transcribe, address=transcribe_address),
            StageDefinition("segment", segment, address=segment_address),
        ),
    )
