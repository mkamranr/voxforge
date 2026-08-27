"""Rendering transcripts as SRT and WebVTT.

**These are valid subtitle files, not compliant ones.** Spec §3 requires
Netflix-style rules — at most 42 characters per line, at most 17 characters per
second, at most two lines, a minimum duration — and enforcing those is M5's
subtitle-segmentation work, alongside the lint panel that reports violations.

M3 emits what the ASR produced, timed as the ASR timed it. A segment here may
well be too long to read. Saying so plainly is better than shipping an export
that looks compliant and is not.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Cue", "cues_from_segments", "to_srt", "to_vtt"]


@dataclass(frozen=True, slots=True)
class Cue:
    """One subtitle cue."""

    index: int
    start: float
    end: float
    text: str


def _clock(seconds: float, *, comma: bool) -> str:
    """Format as HH:MM:SS,mmm (SRT) or HH:MM:SS.mmm (WebVTT).

    Negative values clamp to zero: a cue starting before the recording is a
    timing bug, and emitting a negative timestamp turns it into a file no
    player will load.
    """
    total = max(0.0, seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    whole = int(secs)
    millis = round((secs - whole) * 1000)
    # Rounding can carry into the next second, which would render :60.
    if millis == 1000:
        millis = 0
        whole += 1
        if whole == 60:
            whole = 0
            minutes += 1
            if minutes == 60:
                minutes = 0
                hours += 1

    separator = "," if comma else "."
    return f"{int(hours):02d}:{int(minutes):02d}:{whole:02d}{separator}{millis:03d}"


def cues_from_segments(segments: list[dict[str, object]]) -> list[Cue]:
    """Turn engine segments into cues, dropping empty ones.

    Cues that overlap are nudged apart rather than emitted as-is: a cue that
    starts before the previous one ends renders as overlapping text in most
    players, and Whisper occasionally produces them around a segment boundary.
    """
    cues: list[Cue] = []
    previous_end = 0.0

    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue

        start = max(float(segment.get("start", 0.0) or 0.0), previous_end)  # type: ignore[arg-type]
        end = float(segment.get("end", 0.0) or 0.0)  # type: ignore[arg-type]

        # A zero-length or reversed cue is unreadable; give it a floor.
        if end <= start:
            end = start + 0.5

        cues.append(Cue(index=len(cues) + 1, start=start, end=end, text=text))
        previous_end = end

    return cues


def to_srt(segments: list[dict[str, object]]) -> str:
    """Render as SubRip.

    Blank line between cues and a trailing newline: some players silently drop
    the final cue without one.
    """
    blocks = [
        f"{cue.index}\n"
        f"{_clock(cue.start, comma=True)} --> {_clock(cue.end, comma=True)}\n"
        f"{cue.text}"
        for cue in cues_from_segments(segments)
    ]
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def to_vtt(segments: list[dict[str, object]]) -> str:
    """Render as WebVTT."""
    blocks = [
        f"{_clock(cue.start, comma=False)} --> {_clock(cue.end, comma=False)}\n"
        f"{cue.text}"
        for cue in cues_from_segments(segments)
    ]
    return "WEBVTT\n\n" + "\n\n".join(blocks) + ("\n" if blocks else "")
