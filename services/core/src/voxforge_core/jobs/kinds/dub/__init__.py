"""Dubbing as a resumable, staged job.

The M6 plan describes nine stages. The ordering principle is that the cheap
stage does every check the expensive ones would otherwise discover late.

The stages live in modules by what they work on -- media, audio, text, voice,
then the mux -- and take the services bundle as their first argument. This module
binds them to a bundle and lists them in order, which is the whole of the
pipeline's shape.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any, TypeVar

from voxforge_core.jobs.definitions import JobContext, JobDefinition, StageDefinition
from voxforge_core.jobs.kinds.dub import (
    audio_stages,
    media_stages,
    mux_stage,
    text_stages,
    voice_stages,
)
from voxforge_core.jobs.kinds.dub.common import KIND, SOLE_SPEAKER, DubServices

__all__ = ["KIND", "SOLE_SPEAKER", "STAGE_NAMES", "DubServices", "definition"]

#: The stages in order, for callers that queue a dub without building its
#: definition: the API and the CLI. ``definition`` refuses to drift from it.
STAGE_NAMES = (
    "ingest",
    "demux",
    "separate",
    "transcribe",
    "segment",
    "translate",
    "synthesize",
    "fit",
    "mux",
)

_R = TypeVar("_R")


def _bind(
    function: Callable[[DubServices, JobContext, Mapping[str, Any]], _R],
    services: DubServices,
) -> Callable[[JobContext, Mapping[str, Any]], _R]:
    return partial(function, services)


def _no_address(
    _services: DubServices, _context: JobContext, _previous: Mapping[str, Any]
) -> None:
    return None


def definition(services: DubServices) -> JobDefinition:
    """A dubbing job backed by ``services``."""

    def stage(
        name: str,
        run: Callable[[DubServices, JobContext, Mapping[str, Any]], dict[str, Any]],
        address: Callable[[DubServices, JobContext, Mapping[str, Any]], str | None],
    ) -> StageDefinition:
        return StageDefinition(
            name, _bind(run, services), address=_bind(address, services)
        )

    built = JobDefinition(
        kind=KIND,
        stages=(
            stage("ingest", media_stages.ingest, media_stages.ingest_address),
            stage("demux", media_stages.demux, media_stages.demux_address),
            stage("separate", audio_stages.separate, audio_stages.separate_address),
            stage("transcribe", text_stages.transcribe, text_stages.transcribe_address),
            stage("segment", text_stages.segment, text_stages.segment_address),
            stage("translate", text_stages.translate, text_stages.translate_address),
            # No addresses: each line is checkpointed by its own content-named
            # file, which is finer than a stage address and survives an edit
            # to one line where a stage address would not.
            stage("synthesize", voice_stages.synthesize, _no_address),
            stage("fit", voice_stages.fit, _no_address),
            # Always runs: it writes the export and records it on the project,
            # and a skipped mux would report a file that may have been deleted.
            stage("mux", mux_stage.mux, _no_address),
        ),
    )
    names = tuple(s.name for s in built.stages)
    if names != STAGE_NAMES:  # pragma: no cover - a test builds every definition
        raise AssertionError(f"STAGE_NAMES {STAGE_NAMES} != definition {names}")
    return built
