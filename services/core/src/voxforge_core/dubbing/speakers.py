"""From who-spoke-when to whose-word-is-this.

The diarizer returns turns: stretches of time with a cluster number. The
transcript is words. This module joins them (ADR-025):

- each word takes the speaker whose turn overlaps it most;
- a word inside no turn takes the speaker of the nearest turn, because the
  diarizer drops short speech that the ASR still heard;
- clusters with less than :data:`MIN_SPEECH_S` of speech are folded away
  first, so a cough does not become a speaker in the review UI;
- labels are ``speaker-1…N`` in order of first appearance, so the person who
  speaks first is always ``speaker-1``.

Overlapping speech goes to whichever turn covers more of the word. One voice
speaks it; the dub has no way to say two things at once.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from voxforge_core.dubbing.segmentation import Word

__all__ = [
    "MIN_SPEECH_S",
    "Turn",
    "assign_speakers",
    "label_turns",
    "turns_from_payload",
]

#: A cluster with less speech than this in the whole file is folded away.
MIN_SPEECH_S = 2.0


@dataclass(frozen=True, slots=True)
class Turn:
    """A stretch of time attributed to one speaker."""

    start_s: float
    end_s: float
    speaker: str


def turns_from_payload(raw: Sequence[Mapping[str, Any]]) -> list[Turn]:
    """The engine's ``turns`` as :class:`Turn`, dropping malformed entries.

    Forgiving for the same reason as the transcript join: one bad entry from a
    subprocess should cost one turn, not the diarization.
    """
    turns: list[Turn] = []
    for entry in raw:
        try:
            start, end = float(entry["start"]), float(entry["end"])
            speaker = str(int(entry["speaker"]))
        except (KeyError, TypeError, ValueError):
            continue
        if end > start >= 0:
            turns.append(Turn(start, end, speaker))
    return turns


def label_turns(
    turns: Sequence[Turn], *, min_speech_s: float = MIN_SPEECH_S
) -> list[Turn]:
    """Fold small clusters away and relabel the rest by first appearance.

    If every cluster is below the floor, the largest is kept: a short clip
    with one speaker is still a clip with a speaker.
    """
    speech: dict[str, float] = {}
    for turn in turns:
        speech[turn.speaker] = speech.get(turn.speaker, 0.0) + turn.end_s - turn.start_s
    if not speech:
        return []

    kept = {s for s, seconds in speech.items() if seconds >= min_speech_s}
    if not kept:
        kept = {max(speech, key=lambda s: (speech[s], s))}

    ordered = sorted(
        (t for t in turns if t.speaker in kept), key=lambda t: (t.start_s, t.end_s)
    )
    names: dict[str, str] = {}
    for turn in ordered:
        names.setdefault(turn.speaker, f"speaker-{len(names) + 1}")
    return [replace(turn, speaker=names[turn.speaker]) for turn in ordered]


def _gap(word: Word, turn: Turn) -> float:
    """Distance between a word and a turn; zero when they touch or overlap."""
    return max(turn.start_s - word.end_s, word.start_s - turn.end_s, 0.0)


def assign_speakers(words: Sequence[Word], turns: Sequence[Turn]) -> list[Word]:
    """``words`` with ``speaker`` set from ``turns`` (already labelled).

    A sweep over both lists sorted by start, so a two-hour transcript costs
    linear time rather than words times turns. Ties go to the earlier turn, which
    makes the result deterministic.
    """
    if not turns:
        return list(words)

    ordered = sorted(turns, key=lambda t: (t.start_s, t.end_s))
    result: list[Word] = []
    active: list[Turn] = []
    # The turn that ended latest among those already retired: the nearest
    # candidate behind a word that no active turn covers.
    behind: Turn | None = None
    upcoming = 0

    for word in sorted(words, key=lambda w: (w.start_s, w.end_s)):
        while upcoming < len(ordered) and ordered[upcoming].start_s < word.end_s:
            active.append(ordered[upcoming])
            upcoming += 1
        still: list[Turn] = []
        for turn in active:
            if turn.end_s > word.start_s:
                still.append(turn)
            elif behind is None or turn.end_s > behind.end_s:
                behind = turn
        active = still

        best: Turn | None = None
        best_overlap = 0.0
        for turn in active:
            overlap = min(turn.end_s, word.end_s) - max(turn.start_s, word.start_s)
            if overlap > best_overlap:
                best, best_overlap = turn, overlap

        if best is None:
            ahead = ordered[upcoming] if upcoming < len(ordered) else None
            candidates = [t for t in (behind, ahead, *active) if t is not None]
            best = min(candidates, key=lambda t: _gap(word, t))
        result.append(replace(word, speaker=best.speaker))
    return result
