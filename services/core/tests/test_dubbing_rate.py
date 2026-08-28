"""Speech-rate adaptation: fitting a dubbed line into the shot it belongs to.

Spec §3 is absolute about the failure this prevents -- "never let a dubbed line
run past its shot" -- so the interesting cases here are the ones where that
cannot be honoured within tolerance, and what the plan says about it.
"""

from __future__ import annotations

import pytest

from voxforge_core.dubbing.rate import RateTolerance, plan_rate


class TestAudioThatAlreadyFits:
    def test_is_left_at_its_natural_speed(self) -> None:
        plan = plan_rate(natural_s=2.0, target_s=3.0)
        assert plan.speed == 1.0
        assert plan.resulting_duration_s == pytest.approx(2.0)
        assert plan.overflow_s == 0.0

    def test_is_never_slowed_down_to_fill_the_gap(self) -> None:
        """A short line leaves a pause. Stretching it to fill would sound worse."""
        assert plan_rate(natural_s=1.0, target_s=5.0).speed == 1.0

    def test_that_fits_exactly_needs_no_change(self) -> None:
        plan = plan_rate(natural_s=2.0, target_s=2.0)
        assert plan.speed == 1.0
        assert plan.within_tolerance is True


class TestCompression:
    def test_a_mild_overrun_is_compressed_to_fit_exactly(self) -> None:
        plan = plan_rate(natural_s=2.2, target_s=2.0)
        assert plan.speed == pytest.approx(1.1)
        assert plan.resulting_duration_s == pytest.approx(2.0)
        assert plan.overflow_s == 0.0
        assert plan.within_tolerance is True

    def test_compression_at_exactly_the_tolerance_is_allowed(self) -> None:
        # 2.3 / 2.0 is exactly 1.15, the default limit.
        plan = plan_rate(natural_s=2.3, target_s=2.0)
        assert plan.speed == pytest.approx(1.15)
        assert plan.within_tolerance is True
        assert plan.overflow_s == 0.0

    def test_past_the_tolerance_it_stops_at_the_limit_and_reports_overflow(
        self,
    ) -> None:
        """The alternative -- compressing as far as needed -- is audible.

        Better to leave the line long, say so, and let a human shorten the
        translation.
        """
        plan = plan_rate(natural_s=3.0, target_s=2.0)
        assert plan.speed == pytest.approx(1.15)
        assert plan.resulting_duration_s == pytest.approx(3.0 / 1.15)
        assert plan.overflow_s == pytest.approx(3.0 / 1.15 - 2.0)
        assert plan.within_tolerance is False


class TestHeadroom:
    def test_headroom_absorbs_the_overflow(self) -> None:
        plan = plan_rate(natural_s=3.0, target_s=2.0, headroom_s=1.0)
        assert plan.overflow_s == 0.0
        assert plan.extended_by_s == pytest.approx(3.0 / 1.15 - 2.0)

    def test_headroom_absorbs_only_what_it_has(self) -> None:
        plan = plan_rate(natural_s=3.0, target_s=2.0, headroom_s=0.3)
        assert plan.extended_by_s == pytest.approx(0.3)
        assert plan.overflow_s == pytest.approx(3.0 / 1.15 - 2.3)

    def test_unused_headroom_does_not_extend_the_segment(self) -> None:
        plan = plan_rate(natural_s=1.0, target_s=2.0, headroom_s=5.0)
        assert plan.extended_by_s == 0.0

    def test_compression_is_still_preferred_to_extending(self) -> None:
        """Headroom is the fallback, not the first move.

        A line that fits inside tolerance takes the shot it was given, even
        when there is room after it -- extending changes the edit.
        """
        plan = plan_rate(natural_s=2.2, target_s=2.0, headroom_s=5.0)
        assert plan.extended_by_s == 0.0
        assert plan.speed == pytest.approx(1.1)


class TestTolerance:
    def test_the_band_is_configurable(self) -> None:
        gentle = RateTolerance(max_speed=1.05)
        plan = plan_rate(natural_s=2.2, target_s=2.0, tolerance=gentle)
        assert plan.speed == pytest.approx(1.05)
        assert plan.within_tolerance is False

    def test_a_tolerance_below_one_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="max_speed"):
            RateTolerance(max_speed=0.9)


class TestInvalidInput:
    @pytest.mark.parametrize("natural", [0.0, -1.0])
    def test_rejects_a_non_positive_natural_duration(self, natural: float) -> None:
        with pytest.raises(ValueError, match="natural"):
            plan_rate(natural_s=natural, target_s=2.0)

    @pytest.mark.parametrize("target", [0.0, -1.0])
    def test_rejects_a_non_positive_target_duration(self, target: float) -> None:
        with pytest.raises(ValueError, match="target"):
            plan_rate(natural_s=2.0, target_s=target)

    def test_rejects_negative_headroom(self) -> None:
        with pytest.raises(ValueError, match="headroom"):
            plan_rate(natural_s=2.0, target_s=2.0, headroom_s=-0.5)
