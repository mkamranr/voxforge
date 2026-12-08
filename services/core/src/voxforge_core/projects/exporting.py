"""Write a dub or a book to a ``.voxproj`` (ADR-030)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.engine import Engine as DbEngine

from voxforge_core.db.base import session_scope
from voxforge_core.db.books import BookProject
from voxforge_core.db.dubs import Dub
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.longform.store import book_dir
from voxforge_core.projects.books import book_to_project, book_voice_ids
from voxforge_core.projects.dubs import dub_to_project, dub_voice_ids
from voxforge_core.projects.format import (
    AUDIO_NAME,
    FORMAT_VERSION,
    PROJECT,
    SCRIPT,
    ArchiveWriter,
    canonical_json,
)
from voxforge_core.projects.voices import export_voice
from voxforge_core.version import __version__ as APPLICATION_VERSION

__all__ = ["ExportResult", "Kind", "export_project"]

Kind = Literal["dub", "book"]
_AUDIO_DIRS = {"dub": ("speech", "fit"), "book": ("speech", "rate")}


@dataclass(frozen=True, slots=True)
class ExportResult:
    """What was written."""

    path: Path
    size_bytes: int
    audio_files: int
    voices: int
    source_missing: bool


def _audio(writer: ArchiveWriter, root: Path, kind: Kind) -> int:
    count = 0
    for folder in _AUDIO_DIRS[kind]:
        directory = root / folder
        if not directory.is_dir():
            continue
        for piece in sorted(directory.glob("*.wav")):
            name = f"audio/{folder}/{piece.name}"
            if AUDIO_NAME.match(name):
                writer.add(name, piece)
                count += 1
    return count


def _voices(db_session: Any, ids: set[str]) -> list[dict[str, Any]]:
    voices = []
    for voice_id in sorted(ids):
        profile = db_session.get(VoiceProfile, voice_id)
        if profile is None:
            raise LookupError(f"the project uses voice {voice_id}, which is gone")
        voices.append(export_voice(profile))
    return voices


def export_project(
    db: DbEngine,
    data_dir: Path,
    kind: Kind,
    project_id: str,
    target: Path,
    *,
    lean: bool = False,
) -> ExportResult:
    """Write ``kind`` ``project_id`` to ``target``. LookupError if absent."""
    writer = ArchiveWriter()
    source_missing = False
    with session_scope(db) as session:
        if kind == "dub":
            dub = session.get(Dub, project_id)
            if dub is None:
                raise LookupError(f"no dub {project_id}")
            root = project_dir(data_dir, dub.id)
            source = Path(dub.source_path)
            media = writer.add_media(source) if source.is_file() else None
            source_missing = media is None
            project = dub_to_project(dub, root, media)
            voices = _voices(session, dub_voice_ids(dub))
            title = dub.source_label
        elif kind == "book":
            book = session.get(BookProject, project_id)
            if book is None:
                raise LookupError(f"no book {project_id}")
            root = book_dir(data_dir, book.id)
            cover = Path(book.cover_path) if book.cover_path else None
            media = writer.add_media(cover) if cover and cover.is_file() else None
            project = book_to_project(book, media)
            writer.add(SCRIPT, book.script.encode("utf-8"))
            voices = _voices(session, book_voice_ids(book))
            title = book.title
        else:
            raise ValueError(f"kind must be dub or book, not {kind!r}")

    audio = 0 if lean else _audio(writer, root, kind)
    writer.add(PROJECT, canonical_json(project))
    manifest = {
        "format_version": FORMAT_VERSION,
        "kind": kind,
        "project_id": project_id,
        "title": title,
        "app_version": APPLICATION_VERSION,
        "lean": lean,
        "voices": voices,
    }
    size = writer.write(target, manifest)
    return ExportResult(target, size, audio, len(voices), source_missing)
