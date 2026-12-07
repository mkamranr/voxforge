"""Which job kinds this worker can run.

Built from whatever engines are actually available on this machine, via
``voxforge_core.runtime`` -- the same discovery the backend uses, so the two
processes cannot disagree about which voice a job will render with.

A kind whose engine is missing is simply not registered. The alternative --
registering it and failing at run time -- turns "no TTS engine is installed"
into a failed job with an engine traceback, when it is a setup problem the user
can fix.
"""

from __future__ import annotations

import logging
from functools import partial

from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub, narrate, synthesize, transcribe
from voxforge_core.media.service import MediaService
from voxforge_core.runtime import EngineServices
from voxforge_core.translation.reviewer import reviewer_from_settings

__all__ = ["build_registry"]

logger = logging.getLogger("voxforge.worker")


def build_registry(services: EngineServices) -> JobRegistry:
    """The job kinds available given the engines this machine has."""
    registry = JobRegistry()

    if services.synthesis is not None:
        registry.register(synthesize.definition(services.synthesis))
    else:
        logger.warning("no TTS engine: %r jobs cannot run here", synthesize.KIND)

    dubbing = dub.DubServices(
        media=MediaService(services.settings.ffmpeg_dir),
        transcription=services.transcription,
        db=services.db,
        # None when no MT engine is available. The translate stage reports
        # that as a setup problem, which is better than refusing to register
        # a job whose first five stages work.
        translator=services.translation,
        # Read per dub: the endpoint is a setting the user changes.
        reviewer_source=partial(reviewer_from_settings, services.settings.data_dir),
        separator=services.separation,
        diarizer=services.diarization,
        synthesis=services.synthesis,
    )
    # Re-dubs and exports never transcribe, so they run wherever the worker
    # does. A re-dub with no TTS engine fails on its first line to speak.
    registry.register(dub.redub_definition(dubbing))
    registry.register(dub.export_definition(dubbing))

    # Registered even with no TTS engine, like a re-dub: its plan stage says
    # "start engine-piper", which is the fix, where an unregistered kind
    # would leave the job queued with no explanation.
    registry.register(
        narrate.definition(
            narrate.NarrateServices(
                db=services.db,
                media=dubbing.media,
                synthesis=services.synthesis,
            )
        )
    )

    if services.transcription is not None:
        registry.register(transcribe.definition(services.transcription))
        # Dubbing transcribes, so it lives or dies with the ASR engine.
        # Registering it without one would turn a missing install into a job
        # that fails four stages in, which is the failure this module exists
        # to avoid.
        registry.register(dub.definition(dubbing))
    else:
        logger.warning(
            "no ASR engine: %r and %r jobs cannot run here",
            transcribe.KIND,
            dub.KIND,
        )

    return registry
