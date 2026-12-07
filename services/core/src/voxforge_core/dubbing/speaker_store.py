"""What a dub knows about its speakers, beyond each line's label (M8).

Two writes and one read:

- :func:`record_diarization` keeps what the diarizer ran with and found, so
  the review screen can say "3 speakers found" and a support bundle can say
  which models did it.
- :func:`assign_voice_pool` hands the voices chosen at setup to the speakers
  found, in order of first appearance, round-robin.
- :func:`speaker_summaries` derives each speaker's speech time and a sample
  (their longest line) from the stored lines. Nothing per speaker is stored
  for this: the lines are the truth, and a relabel or a merge changes them.
"""

from __future__ import annotations

import io
import json
import wave
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Engine as DbEngine

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker

__all__ = [
    "SAMPLE_MAX_S",
    "SpeakerSummary",
    "assign_voice_pool",
    "pool_of",
    "record_diarization",
    "speaker_sample",
    "speaker_summaries",
    "summarise_speakers",
]


def record_diarization(db: DbEngine, dub_id: str, info: Mapping[str, Any]) -> None:
    """Store what diarization ran with and found, as JSON on the dub."""
    with session_scope(db) as session:
        dub = session.get(Dub, dub_id)
        if dub is not None:
            dub.diarization = json.dumps(dict(info), sort_keys=True)


def pool_of(raw: str | None) -> list[str]:
    """The stored voice pool as a list, tolerating null and junk."""
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def assign_voice_pool(
    db: DbEngine, dub_id: str, speakers: Sequence[str]
) -> dict[str, str]:
    """Give each speaker a voice from the dub's pool; return what was written.

    ``speakers`` must be in order of first appearance, which is the order of
    their labels. Speaker *k* gets voice *(k - 1) mod n*. A row is written only
    when that voice differs from the dub's own, because a speaker with no row
    already speaks in it (M7), and never over an existing row: a resumed job
    must not undo a choice the editor made in the meantime.
    """
    written: dict[str, str] = {}
    with session_scope(db) as session:
        dub = session.get(Dub, dub_id)
        if dub is None:
            return written
        pool = pool_of(dub.voice_pool)
        if not pool:
            return written
        existing = {
            row.speaker
            for row in session.query(DubSpeaker).filter(DubSpeaker.dub_id == dub_id)
        }
        for index, speaker in enumerate(speakers):
            voice = pool[index % len(pool)]
            if speaker in existing or voice == dub.voice_profile_id:
                continue
            session.add(
                DubSpeaker(dub_id=dub_id, speaker=speaker, voice_profile_id=voice)
            )
            written[speaker] = voice
    return written


@dataclass(frozen=True, slots=True)
class SpeakerSummary:
    """One speaker as the review screen shows them."""

    speaker: str
    lines: int
    #: Sum of the speaker's line durations in the source.
    speech_s: float
    #: The speaker's longest line, as a range of the source audio, so the
    #: editor can hear who they are. None for a speaker with a voice and no
    #: lines, which a relabel can leave behind.
    sample_start_s: float | None
    sample_end_s: float | None
    #: The speaker's own voice, or None when they speak in the dub's (M7).
    voice_profile_id: str | None


def summarise_speakers(
    segments: Iterable[DubSegment], voices: Mapping[str, str]
) -> list[SpeakerSummary]:
    """Speakers with lines in order of first appearance, then voice-only ones."""
    totals: dict[str, tuple[int, float, DubSegment]] = {}
    for row in sorted(segments, key=lambda r: (r.start_seconds, r.index)):
        length = row.end_seconds - row.start_seconds
        count, speech, longest = totals.get(row.speaker, (0, 0.0, row))
        if length > longest.end_seconds - longest.start_seconds:
            longest = row
        totals[row.speaker] = (count + 1, speech + length, longest)
    found = [
        SpeakerSummary(
            speaker=speaker,
            lines=count,
            speech_s=round(speech, 3),
            sample_start_s=sample.start_seconds,
            sample_end_s=sample.end_seconds,
            voice_profile_id=voices.get(speaker),
        )
        for speaker, (count, speech, sample) in totals.items()
    ]
    voiceless = [
        SpeakerSummary(speaker, 0, 0.0, None, None, voice)
        for speaker, voice in sorted(voices.items())
        if speaker not in totals
    ]
    return found + voiceless


def speaker_summaries(db: DbEngine, dub_id: str) -> list[SpeakerSummary]:
    """:func:`summarise_speakers` for one dub, from the database."""
    with session_scope(db) as session:
        dub = session.get(Dub, dub_id)
        if dub is None:
            raise LookupError(f"no dub with id {dub_id}")
        voices = {row.speaker: row.voice_profile_id for row in dub.speakers}
        return summarise_speakers(dub.segments, voices)


#: A sample is for recognising a voice, and a few seconds do that. Capping it
#: keeps a forty-second monologue from being served whole.
SAMPLE_MAX_S = 8.0


def _analysed_audio(raw: str | None) -> Path | None:
    """The audio diarization analysed, as recorded on the dub."""
    if not raw:
        return None
    try:
        recorded = json.loads(raw).get("audio_path")
    except (ValueError, AttributeError):
        return None
    return Path(recorded) if isinstance(recorded, str) and recorded else None


def speaker_sample(db: DbEngine, dub_id: str, speaker: str) -> bytes:
    """A WAV of ``speaker``'s longest line, from the source, at most 8 s.

    From the audio diarization analysed (stage 2's 16 kHz mix, or the vocals
    stem), so the editor hears the original person rather than their dub.
    Raises ``LookupError`` when the dub, the speaker or the audio is missing.
    """
    found = next(
        (s for s in speaker_summaries(db, dub_id) if s.speaker == speaker), None
    )
    if found is None or found.sample_start_s is None or found.sample_end_s is None:
        raise LookupError(f"{speaker} has no lines in this dub")
    with session_scope(db) as session:
        dub = session.get(Dub, dub_id)
        audio = _analysed_audio(dub.diarization if dub is not None else None)
    if audio is None or not audio.is_file():
        raise LookupError("the source audio for this dub is no longer available")

    with wave.open(str(audio), "rb") as source:
        rate = source.getframerate()
        start = max(0, round(found.sample_start_s * rate))
        length = round(
            min(found.sample_end_s - found.sample_start_s, SAMPLE_MAX_S) * rate
        )
        source.setpos(min(start, source.getnframes()))
        frames = source.readframes(max(length, 0))
        params = source.getparams()
    out = io.BytesIO()
    with wave.open(out, "wb") as sample:
        sample.setparams(params)
        sample.writeframes(frames)
    return out.getvalue()
