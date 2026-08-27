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

from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import synthesize, transcribe
from voxforge_core.runtime import EngineServices

__all__ = ["build_registry"]

logger = logging.getLogger("voxforge.worker")


def build_registry(services: EngineServices) -> JobRegistry:
    """The job kinds available given the engines this machine has."""
    registry = JobRegistry()

    if services.synthesis is not None:
        registry.register(synthesize.definition(services.synthesis))
    else:
        logger.warning("no TTS engine: %r jobs cannot run here", synthesize.KIND)

    if services.transcription is not None:
        registry.register(transcribe.definition(services.transcription))
    else:
        logger.warning("no ASR engine: %r jobs cannot run here", transcribe.KIND)

    return registry
