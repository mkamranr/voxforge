"""Stages 7 and 8: speak each line, then fit it into its shot.

A dub with no voice is a subtitles-only dub. Both stages record that and pass
through, so the job still succeeds with its transcript and translation, which
is what a user who only wanted subtitles asked for.

**Pieces are named by what they contain, not by where they sit.** A spoken
line is ``<content address>.wav``, where the address covers the text, the
voice and its settings. A fitted line also carries its speed. Three things
follow from that:

- a resumed stage finds the pieces an earlier attempt made and renders only
  what is missing, which is the per-item checkpoint ``synthesize.py`` has;
- the same line said twice is rendered once;
- a re-dub after one edit re-renders one line, which is what M7's incremental
  re-dub needs and gets without further work here.

Pieces are **not** watermarked here. Stage 9 marks the finished voice track
once, so the mark is not embedded twice in the same audio and nobody has to
decide which copy counts. Nothing in this module's scratch directory leaves
it.
"""

from __future__ import annotations

import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.addressing import content_address
from voxforge_core.audio.wav import write_wav
from voxforge_core.dubbing.rate import plan_rate
from voxforge_core.dubbing.store import edited_texts, record_fit
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import DubServices, scratch, source_address
from voxforge_core.models.catalog import find_model, models_for_engine
from voxforge_core.synthesis import (
    SynthesisPlan,
    SynthesisRequest,
    SynthesisService,
)

__all__ = ["fit", "synthesize", "voice_problem", "wants_voice"]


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


def _seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def _spoken(services: DubServices, context: JobContext, rows: list[Any]) -> list[str]:
    """What each line says: the pipeline's text, unless a human changed it."""
    dub_id = context.request.get("dub_id")
    edits = edited_texts(services.db, str(dub_id)) if dub_id else {}
    return [edits.get(int(row["index"]), str(row.get("text") or "")) for row in rows]


def synthesize(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Render each segment's line, committing progress after every one."""
    if not wants_voice(context):
        context.log("no voice chosen: this dub is subtitles only")
        return {**dict(previous), "voiced": False}

    rows: list[dict[str, Any]] = [dict(row) for row in previous["segments"]]
    texts = _spoken(services, context, rows)
    sample = next((t for t in texts if t.strip()), None)
    if sample is None:
        context.log("no segment has any text to speak", level="warning")
        return {**dict(previous), "voiced": False}

    synthesis, plan = _prepare(services, context, sample)
    work = scratch(context, source_address(previous)) / "voice"
    work.mkdir(parents=True, exist_ok=True)
    profile = plan.profile

    context.declare_items(len(rows))
    for position, (row, text) in enumerate(zip(rows, texts, strict=True)):
        # Between lines, never inside one.
        context.check_cancelled()
        row["spoken_text"] = text
        if not text.strip():
            row["speech_path"] = None
            context.progress(position + 1)
            continue

        address = content_address(
            text=text,
            engine_id=profile.engine_id,
            engine_voice_id=profile.engine_voice_id,
            settings=plan.settings,
        )
        piece = work / f"{address[:32]}.wav"
        if not piece.is_file():
            audio = synthesis.render_one(plan, text)
            # Written then renamed, so a kill mid-write leaves no truncated
            # piece for the next attempt to take as finished.
            partial = piece.with_name(f".{piece.name}.part")
            write_wav(partial, audio)
            partial.replace(piece)
        row["speech_path"] = str(piece)
        row["speech_s"] = _seconds(piece)
        context.progress(position + 1)

    return {
        **dict(previous),
        "voiced": True,
        "voice": {
            "profile_id": profile.id,
            "engine_id": profile.engine_id,
            "engine_voice_id": profile.engine_voice_id,
            "model_sha256": plan.model_sha256,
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
    work = scratch(context, source_address(previous)) / "fit"
    total = float(previous.get("duration_seconds") or 0.0)

    context.declare_items(len(rows))
    fitted: dict[int, float] = {}
    overflowing = 0
    for position, row in enumerate(rows):
        context.check_cancelled()
        speech = row.get("speech_path")
        if not speech:
            context.progress(position + 1)
            continue

        start, end = float(row["start_s"]), float(row["end_s"])
        following = (
            float(rows[position + 1]["start_s"]) if position + 1 < len(rows) else total
        )
        plan = plan_rate(
            natural_s=float(row["speech_s"]),
            # A zero-length segment still has to be spoken somewhere.
            target_s=max(end - start, 0.01),
            headroom_s=max(following - end, 0.0),
        )
        piece = work / f"{Path(str(speech)).stem}-{plan.speed:.4f}.wav"
        if not piece.is_file():
            services.media.retime(Path(str(speech)), piece, speed=plan.speed)

        # The file's length, not the plan's: ffmpeg 8.1's atempo adds about
        # 20 ms of tail, and the review UI should show what will be heard.
        actual = _seconds(piece)
        row["fitted_path"] = str(piece)
        row["fitted_s"] = actual
        row["speed"] = plan.speed
        row["overflow_s"] = plan.overflow_s
        fitted[int(row["index"])] = actual
        overflowing += plan.overflow_s > 0
        context.progress(position + 1)

    if overflowing:
        context.log(
            f"{overflowing} line(s) run past their shot even at the fastest "
            "allowed speed; shorten them in the review",
            level="warning",
        )
    dub_id = context.request.get("dub_id")
    if dub_id:
        record_fit(services.db, str(dub_id), fitted)
    return {**dict(previous), "fitted": True, "segments": rows}
