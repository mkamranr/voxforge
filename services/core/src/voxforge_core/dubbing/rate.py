"""Fitting a dubbed line into the shot it belongs to.

A translated line is rarely the same length as its source, and the difference
has to go somewhere. There are three places it can go, and the order between
them is the whole design:

1. **Compress the audio**, up to a limit. Beyond roughly 15% the artefacts are
   audible, so the limit is real rather than conservative.
2. **Extend into headroom**, if the next segment does not start immediately.
   This changes the edit, so it is a fallback and not a first move.
3. **Report an overflow.** Spec §3 says never let a dubbed line run past its
   shot. When the first two cannot honour that, the honest result is a number
   the interface can show, so a human shortens the translation -- which is the
   only remaining fix and not one this module can make.

Nothing here touches audio. It produces a plan; stage 8 of the dub job applies
it.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["RatePlan", "RateTolerance", "plan_rate"]


@dataclass(frozen=True, slots=True)
class RateTolerance:
    """How far the audio may be compressed before it stops sounding right.

    Only compression has a limit. Slowing a line down to fill a gap is not
    done at all, so there is no lower bound to configure.
    """

    #: 1.15 is a 15% speed-up. Past this, time-stretch artefacts are audible
    #: on speech -- the M5 plan flags the exact figure as needing measurement.
    max_speed: float = 1.15

    def __post_init__(self) -> None:
        """Reject a band that would forbid the thing it exists to bound."""
        if self.max_speed < 1.0:
            raise ValueError(
                f"max_speed {self.max_speed} is below 1.0, which would mean "
                "compressing a line was never allowed",
            )


@dataclass(frozen=True, slots=True)
class RatePlan:
    """What to do with one rendered segment."""

    #: Multiply playback rate by this. 1.0 means leave the audio alone.
    speed: float
    #: How long the segment will be once ``speed`` is applied.
    resulting_duration_s: float
    #: How far past its original end the segment was allowed to run.
    extended_by_s: float
    #: How far it still runs past everything available to it. Non-zero here is
    #: the §3 violation, and the interface must show it.
    overflow_s: float
    #: False when compression was capped rather than sufficient.
    within_tolerance: bool


def plan_rate(
    natural_s: float,
    target_s: float,
    headroom_s: float = 0.0,
    tolerance: RateTolerance | None = None,
) -> RatePlan:
    """Plan how to fit ``natural_s`` of audio into ``target_s`` of shot.

    ``headroom_s`` is the silence after the segment before the next one starts;
    it is consumed only when compression alone is not enough.
    """
    if natural_s <= 0:
        raise ValueError(f"natural_s must be positive, got {natural_s}")
    if target_s <= 0:
        raise ValueError(f"target_s must be positive, got {target_s}")
    if headroom_s < 0:
        raise ValueError(f"headroom_s must not be negative, got {headroom_s}")

    limits = tolerance if tolerance is not None else RateTolerance()

    # Already fits. Leave it alone rather than stretching it to fill the shot:
    # a short line should leave a pause, because that is what a pause is.
    if natural_s <= target_s:
        return RatePlan(
            speed=1.0,
            resulting_duration_s=natural_s,
            extended_by_s=0.0,
            overflow_s=0.0,
            within_tolerance=True,
        )

    ideal_speed = natural_s / target_s
    if ideal_speed <= limits.max_speed:
        return RatePlan(
            speed=ideal_speed,
            resulting_duration_s=natural_s / ideal_speed,
            extended_by_s=0.0,
            overflow_s=0.0,
            within_tolerance=True,
        )

    # Compression alone cannot do it. Take as much as tolerance allows, then
    # borrow from headroom, then report whatever is left over.
    resulting = natural_s / limits.max_speed
    excess = resulting - target_s
    extended = min(excess, headroom_s)
    return RatePlan(
        speed=limits.max_speed,
        resulting_duration_s=resulting,
        extended_by_s=extended,
        overflow_s=excess - extended,
        within_tolerance=False,
    )
