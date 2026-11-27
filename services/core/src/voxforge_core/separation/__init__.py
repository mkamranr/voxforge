"""Splitting a soundtrack into the voice and everything under it (ADR-020).

Opt-in. ADR-020's amendment measured Demucs at RTF 1.39 on the slowest target,
which does not fit spec §2's north star, so a dub separates only when asked
to and when the engine is running (the ``separation`` compose profile).
"""

from voxforge_core.separation.service import SEPARATION_MODEL, SeparationService

__all__ = ["SEPARATION_MODEL", "SeparationService"]
