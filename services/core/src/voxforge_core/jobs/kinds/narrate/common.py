"""What every ``narrate`` stage shares: services, voices and directories."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine

from voxforge_core.jobs.definitions import JobContext
from voxforge_core.longform.store import book_dir
from voxforge_core.media.service import MediaService
from voxforge_core.synthesis import SynthesisPlan, SynthesisRequest, SynthesisService

__all__ = ["KIND", "STAGE_NAMES", "NarrateServices", "Voices", "work_dir"]

KIND = "narrate"
STAGE_NAMES = ("plan", "render", "assemble", "export")


@dataclass(frozen=True)
class NarrateServices:
    """What the stages need. Synthesis is None where no speech engine runs."""

    db: DbEngine
    media: MediaService
    synthesis: SynthesisService | None

    def synthesis_or_raise(self) -> SynthesisService:
        """The speech engine, or the reason there is none."""
        if self.synthesis is None:
            raise LookupError("no speech engine is available here. Start engine-piper.")
        return self.synthesis


class Voices:
    """The synthesis plan for each speaker of one book, prepared once each."""

    def __init__(self, synthesis: SynthesisService, cast: Mapping[str, str]) -> None:
        """Resolve voices from ``cast``; nothing is loaded until asked."""
        self.synthesis = synthesis
        self._cast = dict(cast)
        self._plans: dict[str, SynthesisPlan] = {}

    def plan_for(self, speaker: str) -> SynthesisPlan:
        """The plan for ``speaker``'s voice.

        Raises ``LookupError`` if the voice, or its model, is missing.
        """
        profile = self._cast[speaker]
        if profile not in self._plans:
            self._plans[profile] = self.synthesis.prepare(
                SynthesisRequest(profile_id=profile, text="-")
            )
        return self._plans[profile]

    def describe(self) -> dict[str, dict[str, Any]]:
        """Each speaker resolved so far, for the provenance manifest."""
        described: dict[str, dict[str, Any]] = {}
        for speaker, profile in self._cast.items():
            plan = self._plans.get(profile)
            if plan is None:
                continue
            described[speaker] = {
                "profile_id": plan.profile.id,
                "engine_id": plan.profile.engine_id,
                "engine_voice_id": plan.profile.engine_voice_id,
                "model_sha256": plan.model_sha256,
            }
        return described


def work_dir(context: JobContext) -> Path:
    """The book's directory: pieces, chapters and exports live under it."""
    return book_dir(context.data_dir, str(context.request["book_id"]))
