"""Stages 7 and 8: speak each line, then fit it into its shot.

A dub with no voice is a subtitles-only dub. Both stages record that and pass
through, so the job still succeeds with its transcript and translation, which
is what a user who only wanted subtitles asked for.

**Pieces are named by what they contain, not by where they sit.** A spoken
line is ``speech/<address>.wav`` and a fitted one ``fit/<address>.wav``, with
the addresses from ``dubbing.graph`` (ADR-023). Three things follow:

- a resumed stage finds the pieces an earlier attempt made and renders only
  what is missing, which is the per-item checkpoint ``synthesize.py`` has;
- the same line said twice is rendered once;
- a ``redub`` after one edit re-renders one line, because it builds lines
  with the same functions (``lines.py``) and finds the rest by address.

Pieces are **not** watermarked here. Stage 9 marks each line as it lays it
on the voice track, so the mark is not embedded twice in the same audio.
Nothing in a dub's piece directories leaves it.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.dubbing.rate import RateTolerance
from voxforge_core.dubbing.store import LineOverride, line_overrides, record_lines
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import (
    SOLE_SPEAKER,
    DubServices,
    scratch,
    source_address,
)
from voxforge_core.jobs.kinds.dub.lines import (
    Spoken,
    Voices,
    delivery,
    fit_line,
    project_dir,
    speak,
)
from voxforge_core.models.catalog import find_model, models_for_engine
from voxforge_core.synthesis import (
    SynthesisPlan,
    SynthesisRequest,
    SynthesisService,
)

__all__ = ["fit", "synthesize", "voice_problem", "wants_voice", "work_dir"]


def wants_voice(context: JobContext) -> bool:
    """Whether this dub speaks, or only subtitles."""
    return bool(context.request.get("voice_profile_id"))


def _primary(tag: str) -> str:
    return tag.replace("_", "-").split("-")[0].lower()


def _prepare(
    services: DubServices, context: JobContext, text: str
) -> tuple[SynthesisService, SynthesisPlan]:
    synthesis = services.synthesis
    if synthesis is None:
        raise LookupError(
            "a voice was chosen, but no speech engine is available here. "
            "Dub without a voice for subtitles only, or start engine-piper."
        )
    request = SynthesisRequest(
        profile_id=str(context.request["voice_profile_id"]), text=text
    )
    return synthesis, synthesis.prepare(request)


def voice_problem(services: DubServices, context: JobContext) -> str | None:
    """Why this dub's voice cannot speak its target language, or None.

    Asked at stage 1. A voice that is missing, not installed, or speaks the
    wrong language would otherwise be found at stage 7, after the
    transcription and translation it was waiting on.
    """
    try:
        _synthesis, plan = _prepare(services, context, "-")
    except LookupError as error:
        return str(error)

    profile = plan.profile
    spec = find_model(profile.engine_id, profile.engine_voice_id)
    target = str(context.request["target_language"])
    if spec is None or _primary(target) in {_primary(t) for t in spec.languages}:
        return None

    alternatives = [
        s.key
        for s in models_for_engine(profile.engine_id)
        if _primary(target) in {_primary(t) for t in s.languages}
    ]
    hint = (
        f" Install one with: voxforge models install {profile.engine_id} "
        f"{alternatives[0]}, and make a voice profile from it."
        if alternatives
        else ""
    )
    return (
        f"the voice '{profile.name}' speaks {', '.join(spec.languages)}, but "
        f"this dub is into {target}.{hint}"
    )


def work_dir(context: JobContext, previous: Mapping[str, Any]) -> Path:
    """Where this dub's pieces go: its project directory, else scratch."""
    dub_id = context.request.get("dub_id")
    if dub_id:
        return project_dir(context.data_dir, str(dub_id))
    return scratch(context, source_address(previous))


def _overrides(services: DubServices, context: JobContext) -> dict[int, LineOverride]:
    dub_id = context.request.get("dub_id")
    return line_overrides(services.db, str(dub_id)) if dub_id else {}


def synthesize(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Render each segment's line, committing progress after every one.

    What a line says, who says it and how come from the database when a human
    set them (``dubbing.store.line_overrides``): their wording, their speaker
    label, their compiled direction.
    """
    if not wants_voice(context):
        context.log("no voice chosen: this dub is subtitles only")
        return {**dict(previous), "voiced": False}

    rows: list[dict[str, Any]] = [dict(row) for row in previous["segments"]]
    overrides = _overrides(services, context)
    texts = [
        (o.text if (o := overrides.get(int(row["index"]))) and o.text else None)
        or str(row.get("text") or "")
        for row in rows
    ]
    if not any(t.strip() for t in texts):
        context.log("no segment has any text to speak", level="warning")
        return {**dict(previous), "voiced": False}

    synthesis, default = _prepare(services, context, "-")
    voices = Voices(
        synthesis,
        services.db,
        context.request.get("dub_id"),
        str(context.request["voice_profile_id"]),
    )
    work = work_dir(context, previous)

    context.declare_items(len(rows))
    for position, (row, text) in enumerate(zip(rows, texts, strict=True)):
        # Between lines, never inside one.
        context.check_cancelled()
        override = overrides.get(int(row["index"]))
        speaker = (
            override.speaker if override else str(row.get("speaker") or SOLE_SPEAKER)
        )
        settings, ceiling = delivery(override.direction if override else None)
        row.update(spoken_text=text, speaker=speaker, max_speed=ceiling)
        if not text.strip():
            row.update(speech_path=None, speech_address=None)
            context.progress(position + 1)
            continue

        spoken = speak(synthesis, voices.plan_for(speaker), text, settings, work)
        row.update(
            speech_path=str(spoken.path),
            speech_s=spoken.seconds,
            speech_address=spoken.address,
            voice_profile_id=voices.profile_for(speaker),
        )
        context.progress(position + 1)

    profile = default.profile
    return {
        **dict(previous),
        "voiced": True,
        "voice": {
            "profile_id": profile.id,
            "engine_id": profile.engine_id,
            "engine_voice_id": profile.engine_voice_id,
            "model_sha256": default.model_sha256,
        },
        "segments": rows,
    }


def fit(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Time-stretch each line into its shot, at the dub's sample rate.

    The plan for each line comes from ``dubbing.rate``: compress up to the
    tolerance, then borrow the silence before the next line, then report what
    is left. An overflow is not an error. It is the number the review UI
    shows, because shortening the translation is a human's fix.
    """
    if not previous.get("voiced"):
        return {**dict(previous), "fitted": False}

    rows: list[dict[str, Any]] = [dict(row) for row in previous["segments"]]
    work = work_dir(context, previous)
    total = float(previous.get("duration_seconds") or 0.0)

    context.declare_items(len(rows))
    overflowing = 0
    for position, row in enumerate(rows):
        context.check_cancelled()
        if not row.get("speech_path"):
            row.update(fitted_path=None, fit_address=None, fitted_s=None)
            context.progress(position + 1)
            continue

        start, end = float(row["start_s"]), float(row["end_s"])
        following = (
            float(rows[position + 1]["start_s"]) if position + 1 < len(rows) else total
        )
        fitted = fit_line(
            services.media,
            Spoken(
                Path(str(row["speech_path"])),
                str(row["speech_address"]),
                float(row["speech_s"]),
            ),
            window_s=end - start,
            headroom_s=following - end,
            max_speed=float(row.get("max_speed") or RateTolerance().max_speed),
            work=work,
        )
        row.update(
            fitted_path=str(fitted.path),
            fitted_s=fitted.seconds,
            fitted_frames=fitted.frames,
            fit_address=fitted.address,
            speed=fitted.speed,
            overflow_s=fitted.overflow_s,
        )
        overflowing += fitted.overflow_s > 0
        context.progress(position + 1)

    if overflowing:
        context.log(
            f"{overflowing} line(s) run past their shot even at the fastest "
            "allowed speed; shorten them in the review",
            level="warning",
        )
    dub_id = context.request.get("dub_id")
    if dub_id:
        record_lines(services.db, str(dub_id), rows)
    return {**dict(previous), "fitted": True, "segments": rows}
