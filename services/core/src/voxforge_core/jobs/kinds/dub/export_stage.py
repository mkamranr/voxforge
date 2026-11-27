"""The ``export`` job: mux the current voice track into the download again.

Queued by every ``redub`` (ADR-023). It reads the project from the database
and the track from ``/data/dubs/<dub>/``, never the pipeline's checkpoints,
so it encodes whatever the track is now, however many re-dubs made it so.

It takes minutes for a long film, and it gives way: while ffmpeg runs it
asks whether a re-dub of the same dub is waiting, and stops if one is. That
is a success, recorded as ``superseded``, not a failure. The re-dub queues
a fresh export when it finishes.
"""

from __future__ import annotations

import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.db.models import VoiceProfile
from voxforge_core.dubbing.store import record_output
from voxforge_core.jobs.definitions import JobCancelled, JobContext
from voxforge_core.jobs.kinds.dub.common import DubServices
from voxforge_core.jobs.kinds.dub.mux_stage import export_path, write_provenance
from voxforge_core.jobs.kinds.dub.queueing import redub_waiting
from voxforge_core.media.ffmpeg import FfmpegStopped
from voxforge_core.models.catalog import find_model

__all__ = ["export"]


def _voice(profile: VoiceProfile) -> dict[str, str]:
    spec = find_model(profile.engine_id, profile.engine_voice_id)
    return {
        "profile_id": profile.id,
        "engine_id": profile.engine_id,
        "engine_voice_id": profile.engine_voice_id,
        "model_sha256": spec.primary_file.sha256 if spec else "unknown",
    }


def export(
    services: DubServices, context: JobContext, _previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Encode the dub's track over its bed and source, unless superseded."""
    dub_id = str(context.request["dub_id"])
    with session_scope(services.db) as session:
        row = session.get(Dub, dub_id)
        if row is None:
            raise LookupError(f"dub {dub_id} no longer exists")
        if row.track_path is None or not Path(row.track_path).is_file():
            context.log("there is no voice track to export yet")
            return {"dub_id": dub_id, "output_path": None}
        profile = (
            session.get(VoiceProfile, row.voice_profile_id)
            if row.voice_profile_id
            else None
        )
        if profile is None:
            raise LookupError("this dub's voice was deleted, so it cannot be exported")
        source = Path(row.source_path)
        track = Path(row.track_path)
        bed = Path(row.bed_path) if row.bed_path else None
        has_video = bool(row.has_video)
        output = (
            Path(row.output_path)
            if row.output_path
            else export_path(
                context.data_dir,
                dub_id,
                source,
                row.target_language,
                has_video=has_video,
            )
        )
        bed_level = row.bed_level
        reason = None if row.watermark else row.watermark_disabled_reason
        voice = _voice(profile)

    def should_stop() -> bool:
        return context.is_cancelled() or redub_waiting(context.store, dub_id)

    try:
        services.media.mux(
            source,
            track,
            output,
            has_video=has_video,
            bed=bed if bed is not None and bed.is_file() else None,
            bed_level=bed_level,
            should_stop=should_stop,
        )
    except FfmpegStopped:
        if context.is_cancelled():
            raise JobCancelled() from None
        context.log("a re-dub is waiting, so this export gives way to it")
        return {"dub_id": dub_id, "output_path": None, "superseded": True}

    with wave.open(str(track), "rb") as handle:
        duration_s = handle.getnframes() / float(handle.getframerate())
    manifest = write_provenance(
        services, output, voice, duration_s=duration_s, reason=reason
    )
    record_output(services.db, dub_id, output)
    context.log(f"wrote {output}")
    return {
        "dub_id": dub_id,
        "output_path": str(output),
        "manifest_path": str(manifest),
        "superseded": False,
    }
