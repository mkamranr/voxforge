"""Writing segments out as SRT and WebVTT.

Both formats are read by software this project does not control, so the details
players are strict about are the ones that matter here: SRT separates its
milliseconds with a comma and VTT with a period, VTT must announce itself on
line one, and a cue that is not followed by a blank line swallows the one after
it.

Getting any of those wrong produces a file that opens without complaint and
displays nothing, which is the worst way for an export to fail.
"""

from __future__ import annotations

from collections.abc import Sequence

from voxforge_core.dubbing.subtitles import TimedText

__all__ = ["to_dual_srt", "to_srt", "to_vtt"]

_MS_PER_SECOND = 1000
_SECONDS_PER_MINUTE = 60
_MINUTES_PER_HOUR = 60


def _clock(seconds: float, decimal: str) -> str:
    """``HH:MM:SS`` plus milliseconds, joined by ``decimal``.

    Rounds rather than truncating: a cue built from a 0.9996 s boundary should
    land on 1.000, and truncation would put it 999 ms earlier for no reason a
    reader could see.
    """
    total_ms = max(0, round(seconds * _MS_PER_SECOND))
    ms = total_ms % _MS_PER_SECOND
    total_seconds = total_ms // _MS_PER_SECOND
    secs = total_seconds % _SECONDS_PER_MINUTE
    total_minutes = total_seconds // _SECONDS_PER_MINUTE
    minutes = total_minutes % _MINUTES_PER_HOUR
    hours = total_minutes // _MINUTES_PER_HOUR
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{decimal}{ms:03d}"


def _range(segment: TimedText, decimal: str) -> str:
    """The ``start --> end`` line."""
    start = _clock(segment.start_s, decimal)
    end = _clock(segment.end_s, decimal)
    return f"{start} --> {end}"


def to_srt(segments: Sequence[TimedText]) -> str:
    """SubRip. Cues numbered from one, milliseconds after a comma."""
    cues = [
        f"{index}\n{_range(segment, ',')}\n{segment.text}\n"
        for index, segment in enumerate(segments, start=1)
    ]
    return "\n".join(cues)


def to_vtt(segments: Sequence[TimedText]) -> str:
    """WebVTT. Header first, milliseconds after a period, cues unnumbered.

    Numbering is optional in VTT and is left out, so nothing here can disagree
    with an index the player assigns itself.
    """
    cues = [f"{_range(segment, '.')}\n{segment.text}\n" for segment in segments]
    return "WEBVTT\n\n" + "\n".join(cues)


def to_dual_srt(source: Sequence[TimedText], target: Sequence[TimedText]) -> str:
    """Both languages in one file, source above target.

    Timings come from the **target**, because that is what the viewer is
    hearing. A source line with no counterpart is a segmentation bug worth
    surfacing, so a target shorter than its source is refused rather than
    silently truncated; the reverse is fine, since re-segmentation legitimately
    splits one source line into two translated ones.
    """
    if len(target) < len(source):
        raise ValueError(
            f"target has {len(target)} segments for {len(source)} source "
            "segments; exporting would drop dialogue",
        )

    stacked = [
        TimedText(
            text=(
                f"{source[index].text}\n{line.text}"
                if index < len(source)
                else line.text
            ),
            start_s=line.start_s,
            end_s=line.end_s,
        )
        for index, line in enumerate(target)
    ]
    return to_srt(stacked)
