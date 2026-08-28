"""Writing dub segments out as SRT and WebVTT.

The formatting itself lives in :mod:`voxforge_core.asr.subtitles`, which M3
already needed. This module only adapts -- dub segments are
:class:`~voxforge_core.dubbing.subtitles.TimedText`, transcripts are engine
dicts, and both become cues.

Keeping one renderer matters more than it looks: SRT's comma, VTT's header, the
blank line between cues, and the millisecond carry at ``:59.9996`` are all easy
to get subtly wrong, and two copies would mean fixing each of them twice.

What is genuinely new here is the dual-language form, which has no counterpart
in M3 because a transcript has only one language.
"""

from __future__ import annotations

from collections.abc import Sequence

from voxforge_core.asr.subtitles import Cue, render_srt, render_vtt
from voxforge_core.dubbing.subtitles import TimedText

__all__ = ["to_dual_srt", "to_srt", "to_vtt"]


def _cues(segments: Sequence[TimedText]) -> list[Cue]:
    """Dub segments as cues, numbered from one.

    No overlap nudging, unlike ``cues_from_segments``: segments come from
    ``segment_words``, whose timings are taken from the words themselves and
    therefore cannot overlap. Nudging them would only hide a bug in that.
    """
    return [
        Cue(index=index, start=segment.start_s, end=segment.end_s, text=segment.text)
        for index, segment in enumerate(segments, start=1)
    ]


def to_srt(segments: Sequence[TimedText]) -> str:
    """SubRip. Cues numbered from one, milliseconds after a comma."""
    return render_srt(_cues(segments))


def to_vtt(segments: Sequence[TimedText]) -> str:
    """WebVTT. Header first, milliseconds after a period, cues unnumbered."""
    return render_vtt(_cues(segments))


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
