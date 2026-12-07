"""Finding who speaks when in a dub's source (ADR-025).

On by default. The engine is in the default compose stack and costs a few
seconds a minute of audio, so a dub diarizes unless the user says there is
one speaker.
"""

from voxforge_core.diarization.service import (
    DIARIZATION_MODEL,
    DiarizationService,
    Settings,
)

__all__ = ["DIARIZATION_MODEL", "DiarizationService", "Settings"]
