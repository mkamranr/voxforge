"""The ``redub`` job's last stage: lay rebuilt lines on the track (ADR-023).

The track is written first, then each rebuilt line's addresses and every
line's place are stored, so a stored address always means "this is on the
track". Before touching the file the stage leaves a marker naming the
regions it is about to write. A patch killed halfway is finished by the next
one, which finds the marker and rewrites those regions too, even if the edit
was reverted in between.
"""

from __future__ import annotations

import json
import time
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.dubbing.store import record_lines, record_track
from voxforge_core.dubbing.timeline import Line, layout, write_timeline
from voxforge_core.dubbing.track import Region, patch_track
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import DubServices
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.jobs.kinds.dub.project_state import ProjectState, load_project
from voxforge_core.jobs.kinds.dub.queueing import enqueue_export
from voxforge_core.media.ffmpeg import DUB_SAMPLE_RATE_HZ

__all__ = ["patch"]


def _frames(path: str) -> int:
    with wave.open(path, "rb") as handle:
        return handle.getnframes()


def _marker(track: Path) -> Path:
    return track.with_name(f"{track.name}.patching")


def _track_lines(
    project: ProjectState, refitted: Mapping[str, Mapping[str, Any]]
) -> tuple[list[Line], list[dict[str, Any]]]:
    """Every line that belongs on the track, and the ones that no longer do."""
    lines: list[Line] = []
    dropped: list[dict[str, Any]] = []
    for line in project.lines:
        new = refitted.get(str(line.index))
        if new is not None:
            path, frames = Path(str(new["fitted_path"])), int(new["frames"])
            lines.append(Line(line.index, path, line.start_s, frames))
        elif line.spoken.strip() and line.fitted_path:
            frames = line.placed.frames if line.placed else _frames(line.fitted_path)
            lines.append(Line(line.index, Path(line.fitted_path), line.start_s, frames))
        elif line.speech_address:
            # No longer spoken: forget what was built, and clear its region.
            dropped.append({"index": line.index})
    return lines, dropped


def patch(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Lay the rebuilt lines on the track, then record what is on it."""
    project = load_project(services, context)
    refitted: Mapping[str, Mapping[str, Any]] = previous.get("refitted", {})
    track = (
        Path(project.track_path)
        if project.track_path
        else project_dir(context.data_dir, project.id) / "voice.wav"
    )
    lines, dropped = _track_lines(project, refitted)
    slots = layout(lines, DUB_SAMPLE_RATE_HZ)
    old = {line.index: line.placed for line in project.lines if line.placed}
    rewrite = {int(index) for index in refitted}

    marker = _marker(track)
    if marker.is_file():
        pending = json.loads(marker.read_text(encoding="utf-8"))
        rewrite |= {int(i) for i in pending["rewrite"]}
        for index, (frame, frames) in pending["regions"].items():
            # Whatever an interrupted patch may have written, it is cleared.
            old.setdefault(int(index), Region(frame, frames))
    context.check_cancelled()

    full = bool(previous.get("full")) or not track.is_file()
    if full:
        write_timeline(
            track,
            slots,
            total_s=project.duration_s,
            sample_rate=DUB_SAMPLE_RATE_HZ,
            mark=project.watermark,
        )
        rewritten = [slot.line.index for slot in slots]
    else:
        touched = {
            str(s.line.index): (s.frame, s.line.frames)
            for s in slots
            if s.line.index in rewrite
            or old.get(s.line.index) != Region(s.frame, s.line.frames)
        }
        marker.write_text(
            json.dumps({"rewrite": sorted(rewrite), "regions": touched}),
            encoding="utf-8",
        )
        rewritten = patch_track(
            track,
            old=old,
            slots=slots,
            rewrite=rewrite,
            total_s=project.duration_s,
            sample_rate=DUB_SAMPLE_RATE_HZ,
            mark=project.watermark,
        ).rewritten

    record_lines(services.db, project.id, [*refitted.values(), *dropped])
    version = record_track(
        services.db, project.id, track, slots, {"export_stale": True}
    )
    marker.unlink(missing_ok=True)
    export = enqueue_export(context.store, project.id)

    elapsed = time.time() - float(previous.get("started") or time.time())
    context.log(
        f"re-dubbed {len(refitted)} line(s), rewrote {len(rewritten)} on the "
        f"track in {elapsed:.2f} s; export {export[:8]} queued"
    )
    return {
        "dub_id": project.id,
        "full": full,
        "translated": list(previous.get("translated", [])),
        "spoken": sorted(int(i) for i in previous.get("spoken", {})),
        "refitted": sorted(int(i) for i in refitted),
        "rewritten": rewritten,
        "track_version": version,
        "export_job_id": export,
        "elapsed_s": elapsed,
    }
