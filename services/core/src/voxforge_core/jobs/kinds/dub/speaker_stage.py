"""Stage 5: diarize. Who speaks when, between transcribe and segment (M8).

Spec §8's order. The segmenter needs speakers to break at a change of
speaker, and diarizing after transcription lets a dub that fails to transcribe
fail before paying for this.

The turns are labelled (``speaker-1…N`` by first appearance, small clusters
folded) here, once, so that the segment stage and a resumed job see the same
names. They travel to the segment stage in the stage result, as the ASR
segments do; the project stores per-line speakers, not turns.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.diarization.service import DIARIZATION_MODEL, Settings
from voxforge_core.dubbing.speaker_store import record_diarization
from voxforge_core.dubbing.speakers import Turn, label_turns
from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import KIND, DubServices, source_address

__all__ = [
    "diarization_problem",
    "diarize",
    "diarize_address",
    "parse_speakers",
    "requested_speakers",
    "turns_of",
    "wants_diarization",
]

#: The most speakers a user can ask for. Beyond this the count is a guess,
#: and "detect automatically" is the honest setting.
MAX_SPEAKERS = 20


def requested_speakers(context: JobContext) -> int | None:
    """The count the dub asked for: ``None`` for automatic, else 1 to 20."""
    return parse_speakers(context.request.get("speakers", "auto"))


def parse_speakers(raw: object) -> int | None:
    """``"auto"`` (or absent) as ``None``, else a count from 1 to 20.

    Anything else is refused rather than guessed at, because the wrong guess
    costs a whole dub. Used when a dub is ordered and again at stage 1.
    """
    if raw in (None, "auto"):
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise ValueError(f"speakers must be 'auto' or a number, got {raw!r}")
    try:
        count = int(raw)
    except ValueError:
        raise ValueError(f"speakers must be 'auto' or a number, got {raw!r}") from None
    if not 1 <= count <= MAX_SPEAKERS:
        raise ValueError(f"speakers must be between 1 and {MAX_SPEAKERS}, got {count}")
    return count


def wants_diarization(context: JobContext) -> bool:
    """Whether this dub runs the diarizer: always, unless it has one speaker."""
    return requested_speakers(context) != 1


def diarization_problem(services: DubServices) -> str | None:
    """Why a dub that wants speakers found cannot have them, or None."""
    if services.diarizer is None:
        return (
            "speaker detection is not available here. Dub as one speaker, or "
            "run the stack with the engine-diarize service."
        )
    return services.diarizer.problem()


def _audio(previous: Mapping[str, Any]) -> Path:
    """The vocals stem when stage 3 separated, else stage 2's 16 kHz mono.

    Music under speech is the main source of false speakers, so the stem is
    used whenever one exists.
    """
    return Path(str(previous.get("asr_audio_path") or previous["audio_path"]))


def turns_of(previous: Mapping[str, Any]) -> list[Turn]:
    """The labelled turns a previous diarize stage left, or none."""
    return [
        Turn(float(t["start"]), float(t["end"]), str(t["speaker"]))
        for t in previous.get("speaker_turns", [])
    ]


def diarize(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Find the speakers, or record that the dub has one."""
    dub_id = context.request.get("dub_id")
    if not wants_diarization(context):
        context.log("one speaker: speaker detection skipped")
        if dub_id:
            # The audio path is recorded even here: an editor can still split
            # the lines between speakers by hand, and wants to hear each one.
            record_diarization(
                services.db,
                str(dub_id),
                {"ran": False, "found": 1, "audio_path": str(_audio(previous))},
            )
        return {**dict(previous), "speaker_turns": [], "speakers_found": 1}

    problem = diarization_problem(services)
    if problem is not None or services.diarizer is None:
        # Checked at stage 1 too. Checked again because a resumed job can
        # start here on a machine whose engine has gone away since.
        raise LookupError(problem or "speaker detection is not available here")

    raw = services.diarizer.diarize(
        _audio(previous),
        duration_s=float(previous.get("duration_seconds") or 0.0),
        speakers=requested_speakers(context),
    )
    turns = label_turns(raw)
    found = len({t.speaker for t in turns})
    context.log(f"{found} speaker(s) found in {len(turns)} turn(s)")
    if dub_id:
        record_diarization(
            services.db,
            str(dub_id),
            {
                "ran": True,
                "audio_path": str(_audio(previous)),
                "found": found,
                "requested": context.request.get("speakers", "auto"),
                "model": DIARIZATION_MODEL,
                "threshold": Settings.THRESHOLD,
                "window_shift": Settings.WINDOW_SHIFT,
            },
        )
    return {
        **dict(previous),
        "speaker_turns": [
            {"start": t.start_s, "end": t.end_s, "speaker": t.speaker} for t in turns
        ],
        "speakers_found": max(found, 1),
    }


def diarize_address(
    _services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> str:
    """Stage 5's address: the audio, the models, their tuning, and the count."""
    return stage_address(
        job_kind=KIND,
        stage_name="diarize",
        inputs={
            "source": source_address(previous),
            "audio": str(_audio(previous)),
            "model": DIARIZATION_MODEL,
            "window_shift": Settings.WINDOW_SHIFT,
            "threshold": Settings.THRESHOLD,
            "speakers": context.request.get("speakers", "auto"),
        },
    )
