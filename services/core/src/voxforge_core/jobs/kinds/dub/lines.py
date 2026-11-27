"""Building one line: its voice, its speech, its fit, and their addresses.

Shared by the ``dub`` job's stages 6 to 8 and by ``redub`` (ADR-023). Two
jobs that each had their own idea of how a line is spoken would produce
different addresses for the same line, and a re-dub would then rebuild
everything the first run made.

Pieces are named by their address and kept per dub, in
``/data/dubs/<dub>/``, so a re-dub finds what the first run made without
knowing which scratch directory the source was demuxed into. A job with no
project behind it (the CLI's) keeps them in scratch, as M6 did.
"""

from __future__ import annotations

import dataclasses
import wave
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.audio.wav import write_wav
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import DubSpeaker
from voxforge_core.dubbing.graph import fit_address, speech_address
from voxforge_core.dubbing.rate import RateTolerance, plan_rate
from voxforge_core.media.service import MediaService
from voxforge_core.synthesis import SynthesisPlan, SynthesisRequest, SynthesisService

__all__ = [
    "Fitted",
    "Spoken",
    "Voices",
    "delivery",
    "fit_line",
    "project_dir",
    "speak",
    "speech_address_for",
    "translator_identity",
]

#: Settings a direction may set on a line's synthesis (ADR-024).
_DELIVERY_SETTINGS = ("length_scale", "noise_scale")


def project_dir(data_dir: Path, dub_id: str) -> Path:
    """Where one dub keeps what it owns: its pieces and its voice track."""
    return data_dir / "dubs" / dub_id


def translator_identity(translator: Any, source: str | None, target: str) -> str:
    """Which model translates ``source`` into ``target``, for the address.

    The model's key and hash when the translator can say, so installing a
    newer model for a pair re-translates; otherwise the translator's type.
    """
    model_for = getattr(translator, "model_for", None)
    if callable(model_for) and source:
        spec = model_for(source, target)
        if spec is not None:
            return f"{spec.key}@{spec.primary_file.sha256[:16]}"
    return type(translator).__name__


def delivery(
    direction: Mapping[str, Any] | None,
) -> tuple[dict[str, float], float]:
    """A compiled direction's synthesis settings and speed ceiling.

    The ceiling stays inside ``dubbing.rate``'s band: a direction can forbid
    compression ("slower" gives 1.0), never allow more than the tolerance.
    """
    limit = RateTolerance().max_speed
    if not direction:
        return {}, limit
    settings = {
        key: float(direction[key])
        for key in _DELIVERY_SETTINGS
        if direction.get(key) is not None
    }
    rate = direction.get("rate")
    ceiling = limit if rate is None else min(max(float(rate), 1.0), limit)
    return settings, ceiling


class Voices:
    """The synthesis plan for each speaker of one dub, made once each.

    A speaker with a ``dub_speaker`` row speaks in that voice; every other
    speaker in the dub's own.
    """

    def __init__(
        self,
        synthesis: SynthesisService,
        db: DbEngine,
        dub_id: str | None,
        default_profile: str,
    ) -> None:
        """Resolve voices for ``dub_id``; nothing is loaded until asked."""
        self._synthesis = synthesis
        self._default = default_profile
        self._plans: dict[str, SynthesisPlan] = {}
        self._mapping: dict[str, str] = {}
        if dub_id:
            with session_scope(db) as session:
                self._mapping = {
                    row.speaker: row.voice_profile_id
                    for row in session.scalars(
                        select(DubSpeaker).where(DubSpeaker.dub_id == dub_id)
                    )
                }

    @property
    def synthesis(self) -> SynthesisService:
        """The service the plans render with."""
        return self._synthesis

    def profile_for(self, speaker: str) -> str:
        """The voice profile that speaks ``speaker``'s lines."""
        return self._mapping.get(speaker, self._default)

    def plan_for(self, speaker: str) -> SynthesisPlan:
        """The plan for ``speaker``, prepared on first use."""
        profile = self.profile_for(speaker)
        if profile not in self._plans:
            self._plans[profile] = self._synthesis.prepare(
                SynthesisRequest(profile_id=profile, text="-")
            )
        return self._plans[profile]


@dataclass(frozen=True, slots=True)
class Spoken:
    """One rendered line."""

    path: Path
    address: str
    seconds: float


@dataclass(frozen=True, slots=True)
class Fitted:
    """One line fitted into its shot."""

    path: Path
    address: str
    seconds: float
    frames: int
    speed: float
    overflow_s: float


def _frames(path: Path) -> tuple[int, int]:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes(), handle.getframerate()


def speech_address_for(
    plan: SynthesisPlan, text: str, settings: Mapping[str, float]
) -> str:
    """The address ``speak`` would give this line, without rendering it."""
    profile = plan.profile
    return speech_address(
        text=text,
        engine_id=profile.engine_id,
        engine_voice_id=profile.engine_voice_id,
        model_sha256=plan.model_sha256,
        settings={**plan.settings, **settings},
    )


def speak(
    synthesis: SynthesisService,
    plan: SynthesisPlan,
    text: str,
    settings: Mapping[str, float],
    work: Path,
) -> Spoken:
    """Render ``text`` unless a piece with its address already exists."""
    merged = {**plan.settings, **settings}
    address = speech_address_for(plan, text, settings)
    piece = work / "speech" / f"{address[:32]}.wav"
    if not piece.is_file():
        piece.parent.mkdir(parents=True, exist_ok=True)
        tuned = dataclasses.replace(plan, settings=merged) if settings else plan
        audio = synthesis.render_one(tuned, text)
        # Written then renamed, so a kill mid-write leaves no truncated piece
        # for the next attempt to take as finished.
        partial = piece.with_name(f".{piece.name}.part")
        write_wav(partial, audio)
        partial.replace(piece)
    frames, rate = _frames(piece)
    return Spoken(piece, address, frames / float(rate))


def fit_line(
    media: MediaService,
    spoken: Spoken,
    *,
    window_s: float,
    headroom_s: float,
    max_speed: float,
    work: Path,
) -> Fitted:
    """Time-stretch one line into its shot, unless that was done already.

    The file's length is what is returned, not the plan's: ffmpeg 8.1's
    atempo adds about 20 ms of tail, and the layout has to place what will
    actually be heard.
    """
    address = fit_address(
        speech=spoken.address,
        window_s=window_s,
        headroom_s=headroom_s,
        max_speed=max_speed,
    )
    plan = plan_rate(
        natural_s=spoken.seconds,
        # A zero-length segment still has to be spoken somewhere.
        target_s=max(window_s, 0.01),
        headroom_s=max(headroom_s, 0.0),
        tolerance=RateTolerance(max_speed=max_speed),
    )
    piece = work / "fit" / f"{address[:32]}.wav"
    if not piece.is_file():
        media.retime(spoken.path, piece, speed=plan.speed)
    frames, rate = _frames(piece)
    return Fitted(
        path=piece,
        address=address,
        seconds=frames / float(rate),
        frames=frames,
        speed=plan.speed,
        overflow_s=plan.overflow_s,
    )
