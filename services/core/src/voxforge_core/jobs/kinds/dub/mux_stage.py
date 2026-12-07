"""Stage 9: lay the voice track out, mix it over the bed, and mux the file.

What leaves here is the only audio of the dub that leaves the pipeline, so
this is where spec §6.2 is enforced for dubbing, as ``SynthesisService.store``
enforces it for takes. The voice track is watermarked unless the request
disabled it with a reason, and a provenance manifest is written beside the
file either way.

The output goes to ``/data/exports/<dub>/``, on the data volume rather than
in the scratch directory. Scratch is shared between dubs of the same source
and can be cleaned. An export is the thing the user asked for.

The voice track is **kept**, at ``/data/dubs/<dub>/voice.wav``, with where
each line sits on it. That is what a ``redub`` patches in place and an
``export`` muxes again (ADR-023). A job with no project behind it has
nothing to re-dub, so its track is deleted once it is encoded, as in M6.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voxforge_core.audio import provenance, watermark
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.store import record_output, record_track
from voxforge_core.dubbing.timeline import Line, Slot, layout, write_timeline
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import DubServices, scratch, source_address
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.media.ffmpeg import DUB_SAMPLE_RATE_HZ
from voxforge_core.synthesis import APPLICATION_VERSION, WatermarkRequiredError

__all__ = [
    "export_path",
    "mux",
    "output_path",
    "slots_from",
    "watermark_problem",
    "write_provenance",
]

#: Containers a copied video stream can go back into unchanged. Anything else
#: goes into Matroska, which accepts every codec ffmpeg can copy.
_KEEP_CONTAINER = frozenset({".mp4", ".m4v", ".mov", ".mkv"})


def _marks(context: JobContext) -> bool:
    return bool(context.request.get("watermark", True))


def watermark_problem(context: JobContext) -> str | None:
    """Why this dub's watermark setting is refused, or None. Asked at stage 1."""
    reason = str(context.request.get("watermark_disabled_reason") or "").strip()
    if not _marks(context) and not reason:
        return str(
            WatermarkRequiredError(
                "watermarking can only be disabled with an explicit reason "
                "(spec §6.2); refusing to produce an unmarked dub silently"
            )
        )
    return None


def export_path(
    data_dir: Path, folder: str, source: Path, target: str, *, has_video: bool
) -> Path:
    """Where a dubbed file goes: named after the source and the language."""
    if not has_video:
        suffix = ".m4a"
    elif source.suffix.lower() in _KEEP_CONTAINER:
        suffix = source.suffix.lower()
    else:
        suffix = ".mkv"
    return data_dir / "exports" / folder / f"{source.stem}.{target}{suffix}"


def output_path(context: JobContext, previous: Mapping[str, Any]) -> Path:
    """Where this job's dubbed file goes."""
    return export_path(
        context.data_dir,
        str(context.request.get("dub_id") or context.job_id),
        Path(str(previous["source_path"])),
        str(context.request["target_language"]),
        has_video=bool(previous.get("has_video")),
    )


def slots_from(rows: Sequence[Mapping[str, Any]]) -> list[Slot]:
    """Lay out every line that has fitted audio."""
    lines = [
        Line(
            index=int(row["index"]),
            path=Path(str(row["fitted_path"])),
            start_s=float(row["start_s"]),
            # The file's frames, not the plan's duration: atempo's output can
            # differ from the plan by a few milliseconds.
            frames=int(row["fitted_frames"]),
        )
        for row in rows
        if row.get("fitted_path")
    ]
    return layout(lines, DUB_SAMPLE_RATE_HZ)


def mux(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Write the dubbed file and its provenance manifest."""
    if not previous.get("fitted"):
        context.log("nothing was voiced, so there is no dubbed file to write")
        return {**dict(previous), "output_path": None}

    slots = slots_from(previous["segments"])
    delayed = {
        s.line.index: s.delayed_s(DUB_SAMPLE_RATE_HZ)
        for s in slots
        if s.frame > s.wanted
    }
    if delayed:
        context.log(
            f"{len(delayed)} line(s) start late because the line before ran "
            "past its shot",
            level="warning",
        )

    marked = _marks(context)
    dub_id = context.request.get("dub_id")
    if dub_id:
        voice = project_dir(context.data_dir, str(dub_id)) / "voice.wav"
    else:
        work = scratch(context, source_address(previous)) / "mux" / context.job_id[:16]
        voice = work / "voice.wav"
    track_s = write_timeline(
        voice,
        slots,
        total_s=float(previous.get("duration_seconds") or 0.0),
        sample_rate=DUB_SAMPLE_RATE_HZ,
        mark=marked,
    )

    context.check_cancelled()
    output = output_path(context, previous)
    bed = Path(str(previous["bed_path"])) if previous.get("separated") else None
    if dub_id:
        record_track(
            services.db,
            str(dub_id),
            voice,
            slots,
            {
                "has_video": bool(previous.get("has_video")),
                # The track is padded to it, so a patch must pad to it too.
                "duration_seconds": float(previous.get("duration_seconds") or 0.0)
                or None,
                "bed_path": str(bed) if bed else None,
                "watermark": marked,
                "watermark_disabled_reason": (
                    None if marked else context.request.get("watermark_disabled_reason")
                ),
            },
        )
    services.media.mux(
        Path(str(previous["source_path"])),
        voice,
        output,
        has_video=bool(previous.get("has_video")),
        bed=bed,
        bed_level=float(context.request.get("bed_level", 1.0)),
    )
    if not dub_id:
        # A film-length WAV that only existed to be encoded.
        voice.unlink(missing_ok=True)

    manifest = write_provenance(
        services,
        output,
        previous["voice"],
        duration_s=track_s,
        reason=None
        if marked
        else str(context.request.get("watermark_disabled_reason")),
    )
    if dub_id:
        record_output(services.db, str(dub_id), output)
    context.log(f"wrote {output}")
    return {
        **dict(previous),
        "output_path": str(output),
        "manifest_path": str(manifest),
        "watermarked": marked,
        "delayed": {str(k): v for k, v in delayed.items()},
    }


def write_provenance(
    services: DubServices,
    output: Path,
    voice: Mapping[str, Any],
    *,
    duration_s: float,
    reason: str | None,
) -> Path:
    """Write the provenance manifest beside ``output``.

    ``reason`` is why the watermark was disabled, or None when it is present.
    ``voice`` names the profile, engine, voice and model hash that spoke.
    """
    with session_scope(services.db) as session:
        profile = session.get(VoiceProfile, str(voice["profile_id"]))
        if profile is None:
            raise LookupError(
                f"voice profile {voice['profile_id']} was deleted during the "
                "dub, so its consent cannot be recorded in the provenance"
            )
        consent_class, consent_reference = (
            profile.consent_class,
            profile.consent_reference,
        )
    return provenance.write_manifest(
        output,
        provenance.ProvenanceManifest(
            engine_id=str(voice["engine_id"]),
            engine_voice_id=str(voice["engine_voice_id"]),
            model_hash=str(voice["model_sha256"]),
            consent_class=consent_class,
            consent_reference=consent_reference,
            watermark_scheme=None if reason else watermark.SCHEME,
            watermark_disabled_reason=reason,
            created_at=datetime.now(UTC),
            sample_rate=DUB_SAMPLE_RATE_HZ,
            duration_seconds=duration_s,
            application_version=APPLICATION_VERSION,
        ),
    )
