"""Synthesis as a resumable, per-sentence job.

Three stages, and the middle one is the reason this exists: it renders a
sentence at a time and commits its position after each, so a ``kill -9``
forty minutes into a long narration costs one sentence rather than forty
minutes. Spec §9 only asks for per-stage checkpointing; ADR-016 goes further
here on purpose, because a single atomic "render" stage would make the case
that matters most the case that resumes least.

Rendered sentences are written to a scratch directory named by the job's
content address, so a resumed run finds the ones it already has and re-renders
only what is missing.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.audio.mixing import concatenate
from voxforge_core.audio.segmentation import split_sentences
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.jobs.checkpoints import stage_address
from voxforge_core.jobs.definitions import (
    JobContext,
    JobDefinition,
    StageDefinition,
)
from voxforge_core.synthesis import SynthesisRequest, SynthesisService

__all__ = ["KIND", "definition"]

KIND = "synthesize"


def _request(context: JobContext) -> SynthesisRequest:
    """The synthesis request this job was created from."""
    return SynthesisRequest(
        profile_id=str(context.request["profile_id"]),
        text=str(context.request["text"]),
        watermark=bool(context.request.get("watermark", True)),
        watermark_disabled_reason=(
            str(context.request["watermark_disabled_reason"])
            if context.request.get("watermark_disabled_reason")
            else None
        ),
    )


def _scratch(context: JobContext, address: str) -> Path:
    """Where this job's rendered sentences live.

    Keyed by the plan's content address rather than by the job id, so two jobs
    asking for the same audio share the work -- and so a re-run of a job whose
    text changed does not collide with the pieces of the old one.
    """
    return context.data_dir / "jobs" / "synthesize" / address[:16]


def definition(service: SynthesisService) -> JobDefinition:
    """A synthesis job backed by ``service``."""

    def plan(context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve the request and decide what will be rendered.

        Every reason this cannot succeed -- no such profile, no such voice, a
        watermark disabled without a reason -- is found here, before an engine
        has been started. A long text failing after ten minutes for something
        knowable in the first second is the worst version of this.
        """
        request = _request(context)
        resolved = service.prepare(request)
        sentences = split_sentences(request.text)
        if not sentences:
            raise ValueError("nothing to synthesize after sentence splitting")

        context.log(f"{len(sentences)} sentence(s) to render")
        return {
            "address": resolved.address,
            "sentences": sentences,
            "profile_id": resolved.profile.id,
        }

    def render(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Render each sentence, committing progress after every one."""
        request = _request(context)
        resolved = service.prepare(request)
        sentences: list[str] = list(previous["sentences"])
        scratch = _scratch(context, str(previous["address"]))
        scratch.mkdir(parents=True, exist_ok=True)
        # Only knowable now: the sentence count comes from the plan stage.
        context.declare_items(len(sentences))

        paths: list[str] = []
        for index, sentence in enumerate(sentences):
            # Between items, never inside one. A half-written piece is worse
            # than one extra second of work.
            context.check_cancelled()

            piece = scratch / f"{index:05d}.wav"
            if piece.is_file():
                # Rendered by an earlier attempt. This is the resume.
                paths.append(str(piece))
                context.progress(index + 1, message=f"reused sentence {index + 1}")
                continue

            audio = service.render_one(resolved, sentence)
            # Written before the counter moves. The other order would let a
            # crash in between leave a recorded position with no audio behind
            # it, and the next run would skip a sentence that was never made.
            write_wav(piece, audio)
            paths.append(str(piece))
            context.progress(index + 1, message=f"sentence {index + 1}")

        return {**previous, "pieces": paths}

    def assemble(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
        """Join the pieces and store the result as a take.

        Watermarking happens inside ``service.store``, which is the single
        place spec §6.2 is enforced at rest. Doing it here would be a second
        place to forget it.
        """
        request = _request(context)
        resolved = service.prepare(request)
        pieces: list[AudioBuffer] = [
            read_wav(Path(path)) for path in previous["pieces"]
        ]
        take = service.store(resolved, concatenate(pieces), request.text)

        # The scratch pieces have served their purpose. Left behind they would
        # accumulate a copy of every narration ever generated.
        for path in previous["pieces"]:
            Path(path).unlink(missing_ok=True)

        return {
            "take_id": take.take_id,
            "audio_path": str(take.audio_path),
            "duration_seconds": take.duration_seconds,
            "content_hash": take.content_hash,
            "watermark_scheme": take.watermark_scheme,
        }

    def plan_address(context: JobContext, _previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND, stage_name="plan", inputs=dict(context.request)
        )

    def render_address(context: JobContext, previous: Mapping[str, Any]) -> str:
        return stage_address(
            job_kind=KIND,
            stage_name="render",
            inputs={
                "address": previous.get("address"),
                "count": len(previous.get("sentences", [])),
            },
        )

    return JobDefinition(
        kind=KIND,
        stages=(
            StageDefinition("plan", plan, address=plan_address),
            StageDefinition("render", render, address=render_address),
            # No address on assemble: it writes a take row and a file, and a
            # skipped assemble would leave a job that reported success with no
            # take behind it. Always running it costs one concatenation.
            StageDefinition("assemble", assemble),
        ),
    )
