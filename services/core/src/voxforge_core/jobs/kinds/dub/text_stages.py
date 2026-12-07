"""Stages 4, 6 and 7: transcribe, segment, translate (5, diarize, is its own module).

Everything between the extracted audio and the text that will be spoken. The
segments are persisted after stage 5 and again after stage 6, so a dub that
fails to translate still leaves a transcript and source-language subtitles.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.asr.transcription import TranscriptionRequest
from voxforge_core.dubbing.graph import translation_address
from voxforge_core.dubbing.segmentation import segment_words_by_speaker
from voxforge_core.dubbing.speaker_store import assign_voice_pool
from voxforge_core.dubbing.speakers import assign_speakers
from voxforge_core.dubbing.store import line_overrides, save_segments
from voxforge_core.dubbing.subtitles import TimedText, lint, wrap_lines
from voxforge_core.dubbing.transcript import words_from_segments
from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import JobContext
from voxforge_core.jobs.kinds.dub.common import (
    KIND,
    RULES,
    SOLE_SPEAKER,
    DubServices,
    current_reviewer,
    source_language,
)
from voxforge_core.jobs.kinds.dub.lines import translator_identity
from voxforge_core.jobs.kinds.dub.speaker_stage import turns_of
from voxforge_core.translation.chain import translate_segment

__all__ = [
    "segment",
    "segment_address",
    "transcribe",
    "transcribe_address",
    "translate",
    "translate_address",
]


def _asr_audio(previous: Mapping[str, Any]) -> Path:
    """The vocals stem when stage 3 separated, else the full mix from stage 2."""
    return Path(str(previous.get("asr_audio_path") or previous["audio_path"]))


def transcribe(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Transcribe the extracted audio, with per-word timings.

    Not persisted to the transcript library. A dub's transcript is an
    intermediate this job owns, and filing one row per dub in a library meant
    for transcriptions the user asked for would be clutter.
    """
    if services.transcription is None:
        raise LookupError("no speech recognition engine is available here")
    result = services.transcription.transcribe(
        TranscriptionRequest(
            audio_path=_asr_audio(previous),
            language=source_language(context),
            # Segment boundaries are chosen from word timings. Without them
            # the next stage falls back to whole-utterance granularity, which
            # is far coarser than a dub can use.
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


def segment(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Group the transcript into subtitle segments and lint them.

    Linting happens against the *wrapped* text, because line count and line
    length are properties of what will be displayed rather than of the
    sentence. It runs again after translation, since a segment can be
    compliant in its source language and not in its target.
    """
    words = words_from_segments(previous.get("asr_segments", []))
    turns = turns_of(previous)
    if turns:
        # A segment never spans a change of speaker: one voice speaks it.
        words = assign_speakers(words, turns)
    timed = segment_words_by_speaker(words, RULES)

    if not timed:
        # Unlike M3, silence is a failure rather than a result. An empty
        # transcript is a correct transcription; an empty dub is the original
        # file back, which is not a dub.
        raise ValueError("no speech was found in this file, so there is nothing to dub")

    rows: list[dict[str, Any]] = []
    for index, (piece, speaker) in enumerate(timed):
        lines = wrap_lines(piece.text, RULES)
        displayed = TimedText("\n".join(lines), piece.start_s, piece.end_s)
        rows.append(
            {
                "index": index,
                "start_s": piece.start_s,
                "end_s": piece.end_s,
                "text": piece.text,
                "source_text": piece.text,
                "lines": lines,
                "speaker": speaker or SOLE_SPEAKER,
                "violations": [
                    {"code": str(v.code), "detail": v.detail}
                    for v in lint(displayed, RULES)
                ],
            }
        )

    _save(services, context, rows, previous.get("source_language"))
    dub_id = context.request.get("dub_id")
    if dub_id:
        # Labels are in order of first appearance, so this order is too.
        found = list(dict.fromkeys(row["speaker"] for row in rows))
        assign_voice_pool(services.db, str(dub_id), found)
    context.log(
        f"{len(rows)} subtitle segment(s), "
        f"{len({row['speaker'] for row in rows})} speaker(s)"
    )
    # The raw ASR payload has served its purpose and is large. Carrying it into
    # the job result would store a second copy of every transcript.
    carried = {k: v for k, v in previous.items() if k != "asr_segments"}
    return {**carried, "segments": rows}


def _save(
    services: DubServices,
    context: JobContext,
    rows: list[dict[str, Any]],
    language: Any,
) -> None:
    """Persist to the project, when the job has one.

    The CLI submits dubs with no project row behind them; the pipeline does not
    need one to run.
    """
    dub_id = context.request.get("dub_id")
    if not dub_id:
        return
    save_segments(
        services.db,
        str(dub_id),
        rows,
        str(context.request["target_language"]),
        str(language) if language else None,
    )


def translate(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Translate every segment, running ADR-019's chain when configured.

    A missing engine is reported as the setup problem it is. The segments from
    stage 5 are already stored by then, so the transcript survives and
    source-language subtitles still export -- the user loses the translation,
    not the work.
    """
    target = str(context.request["target_language"])
    if services.translator is None:
        raise RuntimeError(
            "no translation engine is installed, so this file cannot be "
            f"dubbed into {target}. Install one with: voxforge models install "
            "opusmt <source>-<target>",
        )

    reviewer = current_reviewer(services)
    rows = list(previous["segments"])
    language = previous.get("source_language")
    budget = RULES.max_chars_per_line * RULES.max_lines
    source = str(language) if language else None
    translator = translator_identity(services.translator, source, target)
    dub_id = context.request.get("dub_id")
    overrides = line_overrides(services.db, str(dub_id)) if dub_id else {}

    context.declare_items(len(rows))
    translated: list[dict[str, Any]] = []
    for position, row in enumerate(rows):
        context.check_cancelled()
        override = overrides.get(int(row["index"]))
        tone = (override.direction or {}).get("tone") if override else None
        result = translate_segment(
            str(row["source_text"]),
            source,
            target,
            services.translator,
            reviewer,
            max_chars=budget,
            tone=tone,
        )
        translated.append(
            {
                **row,
                "literal_text": result.literal,
                "critique": result.critique,
                "adapted_text": result.adapted,
                "text": result.final,
                "translation_address": translation_address(
                    source_text=str(row["source_text"]),
                    source_language=source,
                    target_language=target,
                    tone=tone,
                    translator=translator,
                    chain=reviewer is not None,
                ),
            }
        )
        context.progress(position + 1)

    degraded = sum(1 for r in translated if r["critique"] is None)
    if reviewer is not None and degraded:
        # Worth saying out loud: the output is the literal translation for
        # these lines, and the review UI will show why.
        context.log(
            f"{degraded} segment(s) fell back to the literal translation",
            level="warning",
        )

    _save(services, context, translated, language)
    return {**dict(previous), "segments": translated}


def transcribe_address(
    _services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> str:
    """Stage 4's address: the audio and the forced language, if any."""
    return stage_address(
        job_kind=KIND,
        stage_name="transcribe",
        inputs={
            "audio_path": str(_asr_audio(previous)),
            "language": source_language(context),
        },
    )


def segment_address(
    _services: DubServices, _context: JobContext, previous: Mapping[str, Any]
) -> str:
    """Stage 6's address: the transcript text, its language, and the turns.

    The turns are in it because they change where segments break: the same
    transcript with different speakers is a different segmentation.
    """
    segments = previous.get("asr_segments", [])
    return stage_address(
        job_kind=KIND,
        stage_name="segment",
        inputs={
            "text": " ".join(str(s.get("text", "")) for s in segments),
            "language": previous.get("source_language"),
            "turns": previous.get("speaker_turns", []),
        },
    )


def translate_address(
    services: DubServices, context: JobContext, previous: Mapping[str, Any]
) -> str | None:
    """Stage 6's address, or none when a reviewer is configured.

    A reviewer's output is not a pure function of the inputs, so claiming an
    address would let a resume skip a pass that might now produce something
    different.
    """
    if current_reviewer(services) is not None:
        return None
    return stage_address(
        job_kind=KIND,
        stage_name="translate",
        inputs={
            "text": " ".join(str(r["text"]) for r in previous["segments"]),
            "target": context.request.get("target_language"),
        },
    )
