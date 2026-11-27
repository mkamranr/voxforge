"""The ``redub`` job: rebuild only what an edit changed (ADR-023).

Five stages: plan, translate, synthesize, fit, patch. Every stage reads the
project from the database rather than from the source file, so a re-dub
never demuxes, separates or transcribes.

**What is written when** is the part with a design in it:

- *translate* stores new wording at once. Subtitles show it immediately,
  and everything downstream is addressed from the text, so nothing is lost
  if a later stage fails.
- *synthesize* and *fit* store nothing. They pass what they built forward.
- *patch* writes the track, then stores each rebuilt line's addresses and
  every line's place, so a stored address always means "this is on the
  track". Before touching the file it leaves a marker naming the regions
  it is about to write. A patch killed halfway is finished by the next one,
  which finds the marker and rewrites those regions too, even if the edit
  was reverted in between.
"""

from __future__ import annotations

import time
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import DubSegment
from voxforge_core.dubbing.graph import fit_address, translation_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import RULES, DubServices, current_reviewer
from voxforge_core.jobs.kinds.dub.lines import (
    Spoken,
    Voices,
    delivery,
    fit_line,
    project_dir,
    speak,
    speech_address_for,
    translator_identity,
)
from voxforge_core.jobs.kinds.dub.project_state import (
    ProjectLine,
    ProjectState,
    load_project,
)
from voxforge_core.translation.chain import translate_segment

__all__ = ["fit", "plan", "synthesize", "translate"]


def plan(
    services: DubServices, context: JobContext, _previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Check the project can be re-dubbed, and note when it started."""
    project = load_project(services, context)
    if project.voice_profile_id is None:
        raise ValueError("this dub has no voice, so there is nothing to re-dub")
    full = project.track_path is None or not Path(project.track_path).is_file()
    if full:
        context.log("no voice track yet: this re-dub rebuilds it in full")
    return {"dub_id": project.id, "full": full, "started": time.time()}


def translate(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Re-translate the lines whose translation address moved.

    A human's wording is never replaced. A line translated before addresses
    were stored is adopted as it is rather than translated again.
    """
    project = load_project(services, context)
    reviewer = current_reviewer(services)
    translator = services.translator
    identity = translator_identity(
        translator, project.source_language, project.target_language
    )
    adopt: dict[int, str] = {}
    redo: list[tuple[ProjectLine, str]] = []
    for line in project.lines:
        if line.edited:
            continue
        address = translation_address(
            source_text=line.source_text,
            source_language=project.source_language,
            target_language=project.target_language,
            tone=(line.direction or {}).get("tone"),
            translator=identity,
            chain=reviewer is not None,
        )
        if address == line.translation_address:
            continue
        if line.translation_address is None and line.literal:
            adopt[line.index] = address
        else:
            redo.append((line, address))

    if redo and translator is None:
        context.log(
            f"{len(redo)} line(s) need translating, but no translation engine "
            "is installed; they keep their current wording",
            level="warning",
        )
        redo = []

    context.declare_items(len(redo))
    results: dict[int, tuple[str, Any]] = {}
    for position, (line, address) in enumerate(redo):
        context.check_cancelled()
        if translator is None:  # emptied above; this is for the type checker
            break
        results[line.index] = (
            address,
            translate_segment(
                line.source_text,
                project.source_language,
                project.target_language,
                translator,
                reviewer,
                max_chars=RULES.max_chars_per_line * RULES.max_lines,
                tone=(line.direction or {}).get("tone"),
            ),
        )
        context.progress(position + 1)

    with session_scope(services.db) as session:
        for segment in session.query(DubSegment).filter(
            DubSegment.dub_id == project.id,
            DubSegment.index.in_(list(adopt) + list(results)),
        ):
            if segment.index in adopt:
                segment.translation_address = adopt[segment.index]
                continue
            address, result = results[segment.index]
            segment.translation_address = address
            segment.literal_text = result.literal
            segment.critique = result.critique
            segment.adapted_text = result.adapted
    return {**dict(previous), "translated": sorted(results)}


def _voices(services: DubServices, project: ProjectState) -> Voices:
    if services.synthesis is None:
        raise LookupError("no speech engine is available here; start engine-piper")
    if project.voice_profile_id is None:
        raise ValueError("this dub has no voice, so there is nothing to re-dub")
    return Voices(services.synthesis, services.db, project.id, project.voice_profile_id)


def synthesize(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Render the lines whose speech address moved, and only those."""
    project = load_project(services, context)
    voices = _voices(services, project)
    work = project_dir(context.data_dir, project.id)
    stale: list[tuple[ProjectLine, str, dict[str, float]]] = []
    for line in project.lines:
        if not line.spoken.strip():
            continue
        settings, _ceiling = delivery(line.direction)
        plan_ = voices.plan_for(line.speaker)
        address = speech_address_for(plan_, line.spoken, settings)
        if address != line.speech_address or previous.get("full"):
            stale.append((line, address, settings))

    context.declare_items(len(stale))
    spoken: dict[str, dict[str, Any]] = {}
    for position, (line, _address, settings) in enumerate(stale):
        context.check_cancelled()
        piece = speak(
            voices.synthesis, voices.plan_for(line.speaker), line.spoken, settings, work
        )
        spoken[str(line.index)] = {
            "path": str(piece.path),
            "address": piece.address,
            "seconds": piece.seconds,
        }
        context.progress(position + 1)
    return {**dict(previous), "spoken": spoken}


def _seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def fit(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Fit the lines whose fit address moved: new speech, or a new ceiling."""
    project = load_project(services, context)
    work = project_dir(context.data_dir, project.id)
    spoken: Mapping[str, Mapping[str, Any]] = previous.get("spoken", {})
    full = bool(previous.get("full"))
    lines = project.lines
    todo: list[tuple[ProjectLine, str, float, float]] = []
    for position, line in enumerate(lines):
        new = spoken.get(str(line.index))
        speech = str(new["address"]) if new else line.speech_address
        if not speech or not line.spoken.strip():
            continue
        following = (
            lines[position + 1].start_s
            if position + 1 < len(lines)
            else project.duration_s
        )
        headroom = following - line.end_s
        _settings, ceiling = delivery(line.direction)
        address = fit_address(
            speech=speech,
            window_s=line.end_s - line.start_s,
            headroom_s=headroom,
            max_speed=ceiling,
        )
        if full or address != line.fit_address:
            todo.append((line, speech, headroom, ceiling))

    context.declare_items(len(todo))
    voices: Voices | None = None
    refitted: dict[str, dict[str, Any]] = {}
    for position, (line, speech, headroom, ceiling) in enumerate(todo):
        context.check_cancelled()
        path = work / "speech" / f"{speech[:32]}.wav"
        if path.is_file():
            piece = Spoken(path, speech, _seconds(path))
        else:
            # The piece was removed since it was made. Render it again rather
            # than fail: its address says exactly what it was.
            voices = voices or _voices(services, project)
            settings, _ceiling = delivery(line.direction)
            piece = speak(
                voices.synthesis,
                voices.plan_for(line.speaker),
                line.spoken,
                settings,
                work,
            )
        fitted = fit_line(
            services.media,
            piece,
            window_s=line.end_s - line.start_s,
            headroom_s=headroom,
            max_speed=ceiling,
            work=work,
        )
        refitted[str(line.index)] = {
            "index": line.index,
            "speech_address": piece.address,
            "fit_address": fitted.address,
            "fitted_path": str(fitted.path),
            "fitted_s": fitted.seconds,
            "frames": fitted.frames,
        }
        context.progress(position + 1)
    return {**dict(previous), "refitted": refitted}
