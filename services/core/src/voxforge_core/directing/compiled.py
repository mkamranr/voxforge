"""What a direction note compiles to, and the ranges it is held inside.

The ranges are where Piper still sounds like speech and where stage 8 still
sounds like the voice it stretched. Both compilers clamp to them, so an
endpoint that answers ``length_scale: 9`` gets 1.5, not a line nine times
as long.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from voxforge_core.dubbing.rate import RateTolerance

__all__ = [
    "LENGTH_SCALE_RANGE",
    "NOISE_SCALE_RANGE",
    "Direction",
    "clamp",
]

LENGTH_SCALE_RANGE = (0.7, 1.5)
NOISE_SCALE_RANGE = (0.3, 1.0)
#: A direction's speed ceiling for stage 8: from "never compress" to the
#: tolerance ``dubbing.rate`` already allows.
RATE_RANGE = (1.0, RateTolerance().max_speed)


def clamp(value: float, bounds: tuple[float, float]) -> float:
    """``value`` held inside ``bounds``."""
    low, high = bounds
    return min(max(value, low), high)


@dataclass(frozen=True, slots=True)
class Direction:
    """One compiled note. Every setting is optional: None leaves it alone."""

    #: Stage 8's speed ceiling for the line.
    rate: float | None = None
    length_scale: float | None = None
    noise_scale: float | None = None
    #: The register the adapt pass is asked for. Needs the endpoint.
    tone: str | None = None
    #: Kept for engines that take an instruction (M11). Unused before then.
    instruct: str | None = None
    #: The words or phrases that took effect, and the ones that did not.
    applied: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    compiler: Literal["rules", "endpoint"] = "rules"

    def __post_init__(self) -> None:
        """Hold every number inside its range, whoever compiled it."""
        for name, bounds in (
            ("rate", RATE_RANGE),
            ("length_scale", LENGTH_SCALE_RANGE),
            ("noise_scale", NOISE_SCALE_RANGE),
        ):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, round(clamp(float(value), bounds), 4))

    def to_json(self) -> str:
        """The stored form, on ``dub_segment.direction_json``."""
        return json.dumps(asdict(self), sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> Direction:
        """Rebuild a stored direction."""
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})
