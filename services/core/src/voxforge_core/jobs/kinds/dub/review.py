"""What the review screen changes, and the re-dub each change queues.

Shared by the API and the CLI. Every change here is followed by
:func:`requeue`, which queues a ``redub`` once the project has a voice
track to patch. Before then the first ``dub`` job is still running and reads
these same rows when it reaches each stage, so it picks the change up itself.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine as DbEngine
from sqlalchemy import select

from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub, DubSegment, DubSpeaker
from voxforge_core.db.models import VoiceProfile
from voxforge_core.directing import Chat, compile_note
from voxforge_core.jobs.kinds.dub.queueing import REDUB_KIND, enqueue_redub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore

__all__ = [
    "edit_line",
    "merge_speaker",
    "redub_pending",
    "requeue",
    "set_speaker_voice",
]


def edit_line(
    db: DbEngine,
    dub_id: str,
    index: int,
    *,
    adapted_text: str | None = None,
    direction: str | None = None,
    speaker: str | None = None,
    chat: Chat | None = None,
    cache_dir: Path | None = None,
) -> None:
    """Change one line. Raises ``LookupError`` for a missing dub or line.

    A direction is compiled here, once, when it is saved (ADR-024). An empty
    direction clears it.
    """
    with session_scope(db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise LookupError("no such dub")
        target = project.target_language
        segment = session.scalar(
            select(DubSegment).where(
                DubSegment.dub_id == dub_id, DubSegment.index == index
            )
        )
        if segment is None:
            raise LookupError("no such segment")
        if adapted_text is not None:
            segment.adapted_text = adapted_text
            segment.edited = True
        if speaker is not None:
            segment.speaker = speaker
        if direction is not None and direction.strip() != (segment.direction or ""):
            note = direction.strip()
            segment.direction = note or None
            segment.direction_json = (
                compile_note(note, target, chat=chat, cache_dir=cache_dir).to_json()
                if note
                else None
            )


def set_speaker_voice(
    db: DbEngine, dub_id: str, speaker: str, voice_profile_id: str | None
) -> None:
    """Give ``speaker`` a voice in ``dub_id``, or return them to the dub's.

    Raises ``LookupError`` for a missing dub or voice profile.
    """
    with session_scope(db) as session:
        if session.get(Dub, dub_id) is None:
            raise LookupError("no such dub")
        if voice_profile_id is not None and (
            session.get(VoiceProfile, voice_profile_id) is None
        ):
            raise LookupError(f"no voice profile with id {voice_profile_id}")
        row = session.get(DubSpeaker, (dub_id, speaker))
        if voice_profile_id is None:
            if row is not None:
                session.delete(row)
        elif row is None:
            session.add(
                DubSpeaker(
                    dub_id=dub_id, speaker=speaker, voice_profile_id=voice_profile_id
                )
            )
        else:
            row.voice_profile_id = voice_profile_id


def merge_speaker(db: DbEngine, dub_id: str, speaker: str, into: str) -> int:
    """Relabel every line of ``speaker`` as ``into``; return how many moved.

    Over-splitting is diarization's commonest error (ADR-025), and this is its
    fix: one transaction rather than a relabel per line. The merged speaker's
    voice row goes with them. Only lines whose voice actually changes are
    re-dubbed, because the re-dub diffs each line's speech address (ADR-023).

    Raises ``LookupError`` for a missing dub or a speaker with no lines, and
    ``ValueError`` for a merge into themselves.
    """
    if speaker == into:
        raise ValueError("a speaker cannot be merged into themselves")
    with session_scope(db) as session:
        if session.get(Dub, dub_id) is None:
            raise LookupError("no such dub")
        lines = {
            label: list(
                session.scalars(
                    select(DubSegment).where(
                        DubSegment.dub_id == dub_id, DubSegment.speaker == label
                    )
                )
            )
            for label in (speaker, into)
        }
        for label, found in lines.items():
            if not found:
                raise LookupError(f"{label} has no lines in this dub")
        for segment in lines[speaker]:
            segment.speaker = into
        row = session.get(DubSpeaker, (dub_id, speaker))
        if row is not None:
            session.delete(row)
        return len(lines[speaker])


def requeue(db: DbEngine, jobs: JobStore, dub_id: str) -> str | None:
    """Queue a re-dub if the project has a track to patch; return its id."""
    with session_scope(db) as session:
        project = session.get(Dub, dub_id)
        if project is None or project.track_path is None:
            return None
        if project.voice_profile_id is None:
            return None
    return enqueue_redub(jobs, dub_id)


def redub_pending(jobs: JobStore, dub_id: str) -> bool:
    """Whether a re-dub of ``dub_id`` is queued or running."""
    return any(
        job.kind == REDUB_KIND and job.request.get("dub_id") == dub_id
        for job in jobs.list_jobs(states=[JobState.QUEUED, JobState.RUNNING])
    )
