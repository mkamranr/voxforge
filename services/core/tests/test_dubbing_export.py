"""Subtitle export: SRT, VTT, and the dual-language form.

Both formats are parsed by software nobody here controls, so the tests are
about the parts players are strict on -- the timestamp separator, the comma
versus the period, the blank line between cues, and the header VTT requires.
"""

from __future__ import annotations

import pytest

from voxforge_core.dubbing.export import to_dual_srt, to_srt, to_vtt
from voxforge_core.dubbing.subtitles import TimedText

ONE = TimedText("Hello there.", 0.0, 2.5)
TWO = TimedText("Second line.", 3.0, 5.25)


class TestSrt:
    def test_numbers_cues_from_one(self) -> None:
        """Not zero. Players that show a cue index would display 0 first."""
        assert to_srt([ONE, TWO]).startswith("1\n")
        assert "\n2\n" in to_srt([ONE, TWO])

    def test_uses_a_comma_for_the_decimal(self) -> None:
        """Use SRT's own separator.

        A period here is the most common way to produce a file VLC opens and
        shows nothing from.
        """
        assert "00:00:00,000 --> 00:00:02,500" in to_srt([ONE])

    def test_separates_cues_with_a_blank_line(self) -> None:
        assert "\n\n" in to_srt([ONE, TWO])

    def test_ends_with_a_trailing_newline(self) -> None:
        assert to_srt([ONE]).endswith("\n")

    def test_keeps_wrapped_lines_as_lines(self) -> None:
        wrapped = TimedText("First line\nSecond line", 0.0, 2.0)
        assert "First line\nSecond line" in to_srt([wrapped])

    def test_handles_times_past_an_hour(self) -> None:
        long = TimedText("Late.", 3661.5, 3662.0)
        assert "01:01:01,500 --> 01:01:02,000" in to_srt([long])

    def test_rounds_milliseconds_rather_than_truncating(self) -> None:
        assert "00:00:00,001" in to_srt([TimedText("x", 0.0006, 1.0)])

    def test_an_empty_list_produces_an_empty_file(self) -> None:
        assert to_srt([]) == ""


class TestVtt:
    def test_starts_with_the_required_header(self) -> None:
        """A VTT without WEBVTT on the first line is rejected outright."""
        assert to_vtt([ONE]).startswith("WEBVTT\n")

    def test_uses_a_period_for_the_decimal(self) -> None:
        assert "00:00:00.000 --> 00:00:02.500" in to_vtt([ONE])

    def test_does_not_number_cues(self) -> None:
        """Leave cues unnumbered.

        Numbering is optional in VTT, and omitting it avoids disagreeing with
        any index the player assigns itself.
        """
        assert "\n1\n" not in to_vtt([ONE, TWO])

    def test_an_empty_list_still_has_the_header(self) -> None:
        """Keep the header even with no cues.

        A player given a headerless empty file reports a parse error rather
        than an empty track.
        """
        assert to_vtt([]).startswith("WEBVTT")


class TestDualLanguage:
    def test_stacks_source_above_target(self) -> None:
        source = [TimedText("Hello there.", 0.0, 2.5)]
        target = [TimedText("Hallo da.", 0.0, 2.5)]
        assert "Hello there.\nHallo da." in to_dual_srt(source, target)

    def test_takes_its_timings_from_the_target(self) -> None:
        """The target is what the viewer hears, so it owns the timing."""
        source = [TimedText("Hello.", 0.0, 9.0)]
        target = [TimedText("Hallo.", 0.0, 2.5)]
        assert "00:00:00,000 --> 00:00:02,500" in to_dual_srt(source, target)

    def test_a_missing_source_line_still_exports_the_target(self) -> None:
        """Export the target even with no source counterpart.

        A translation can outnumber its source after re-segmentation, and
        dropping the cue would lose dialogue.
        """
        target = [TimedText("Hallo.", 0.0, 2.0), TimedText("Extra.", 2.0, 4.0)]
        result = to_dual_srt([TimedText("Hello.", 0.0, 2.0)], target)
        assert "Extra." in result

    def test_refuses_a_target_shorter_than_its_source(self) -> None:
        """Silently dropping source lines would hide a segmentation bug."""
        with pytest.raises(ValueError, match="target"):
            to_dual_srt(
                [TimedText("a", 0.0, 1.0), TimedText("b", 1.0, 2.0)],
                [TimedText("x", 0.0, 1.0)],
            )
