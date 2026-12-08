"""Open a ``.voxproj`` into this data directory (ADR-030).

Nothing is written until everything has been checked: the archive passes the
shared guard, the manifest parses and migrates, and every entry is extracted
to a staging folder and matched against the sha256 the manifest lists. An
entry the manifest does not list is refused. Then, in one transaction, the
voices and the project are created, and the staged files are moved into the
new project's directory. A failure removes what was staged.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy.engine import Engine as DbEngine

from voxforge_core.archives import ArchiveRefused, GuardedArchive, Limits
from voxforge_core.db.base import session_scope
from voxforge_core.db.books import BookProject
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.longform.store import book_dir
from voxforge_core.projects.books import book_from_project
from voxforge_core.projects.dubs import dub_from_project
from voxforge_core.projects.format import (
    AUDIO_NAME,
    KINDS,
    MANIFEST,
    MEDIA_NAME,
    PROJECT,
    SCRIPT,
)
from voxforge_core.projects.migrations import NewerFormat, migrate
from voxforge_core.projects.voices import import_voices

__all__ = ["ImportResult", "ProjectRefused", "import_project"]

_JSON_LIMIT: Final = 64 * 1024 * 1024


class ProjectRefused(ValueError):
    """The file cannot be opened; the message says why."""


@dataclass(frozen=True, slots=True)
class ImportResult:
    """What the import made."""

    kind: str
    project_id: str
    voices_created: int
    voices_reused: int
    audio_files: int


def _json(archive: GuardedArchive, name: str) -> dict[str, Any]:
    if archive.entries[name].file_size > _JSON_LIMIT:
        raise ProjectRefused(f"{name} is too large")
    try:
        loaded = json.loads(archive.read(name).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProjectRefused(f"{name} is not valid JSON ({error})") from None
    if not isinstance(loaded, dict):
        raise ProjectRefused(f"{name} is not a JSON object")
    return loaded


def _stage(archive: GuardedArchive, listed: dict[str, str], staging: Path) -> None:
    """Extract every listed entry, checking its sha256 as it is written."""
    present = archive.names - {MANIFEST}
    unlisted = sorted(present - set(listed))
    if unlisted:
        raise ProjectRefused(f"{unlisted[0]} is in the file but not in its manifest")
    for name, expected in sorted(listed.items()):
        if name not in present:
            raise ProjectRefused(f"the manifest lists {name}, which is missing")
        if not (
            name in (PROJECT, SCRIPT)
            or AUDIO_NAME.match(name)
            or MEDIA_NAME.match(name)
        ):
            raise ProjectRefused(f"{name} is not something a .voxproj holds")
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with target.open("wb") as sink:
            for block in archive.stream(name):
                digest.update(block)
                sink.write(block)
        if digest.hexdigest() != expected:
            raise ProjectRefused(
                f"{name} does not match its checksum; the file is damaged"
            )


def _place(staging: Path, prefix: str, destination: Path) -> int:
    source = staging / prefix
    if not source.is_dir():
        return 0
    count = 0
    for piece in sorted(source.rglob("*.wav")):
        target = destination / piece.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(piece), target)
        count += 1
    return count


def import_project(
    db: DbEngine, data_dir: Path, path: Path, limits: Limits
) -> ImportResult:
    """Create the project ``path`` holds; refuses with :class:`ProjectRefused`."""
    try:
        with GuardedArchive(path, path.name, limits) as archive:
            if MANIFEST not in archive.names:
                raise ProjectRefused(
                    f"{path.name} has no manifest.json; not a .voxproj"
                )
            manifest = _json(archive, MANIFEST)
            listed = manifest.get("files")
            if not isinstance(listed, dict) or PROJECT not in listed:
                raise ProjectRefused("the manifest lists no project.json")
            scratch = data_dir / "scratch"
            scratch.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="voxproj-", dir=scratch) as tmp:
                staging = Path(tmp)
                _stage(archive, {str(k): str(v) for k, v in listed.items()}, staging)
                project = json.loads((staging / PROJECT).read_text("utf-8"))
                manifest, project = migrate(manifest, project)
                return _create(db, data_dir, path.name, manifest, project, staging)
    except ArchiveRefused as error:
        raise ProjectRefused(str(error)) from None
    except NewerFormat as error:
        raise ProjectRefused(str(error)) from None
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, ProjectRefused):
            raise
        raise ProjectRefused(
            f"{path.name} is not a project VoxForge can open: {error}"
        ) from None


def _create(
    db: DbEngine,
    data_dir: Path,
    filename: str,
    manifest: dict[str, Any],
    project: dict[str, Any],
    staging: Path,
) -> ImportResult:
    kind = manifest.get("kind")
    if kind not in KINDS:
        raise ProjectRefused(f"kind {kind!r} is not dub or book")
    origin = f"{filename} (project {manifest.get('project_id', '?')})"
    placed: list[Path] = []
    try:
        return _create_rows(
            db, data_dir, kind, origin, project, manifest, staging, placed
        )
    except BaseException:
        # The transaction rolled back; take back the files it would have owned.
        for item in placed:
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
        raise


def _create_rows(
    db: DbEngine,
    data_dir: Path,
    kind: str,
    origin: str,
    project: dict[str, Any],
    manifest: dict[str, Any],
    staging: Path,
    placed: list[Path],
) -> ImportResult:
    with session_scope(db) as session:
        voices, created, reused = import_voices(
            session, manifest.get("voices", []), origin
        )
        if kind == "dub":
            media = project["dub"].get("source_media")
            source: Path | None = None
            if media:
                source = data_dir / "media" / "imported" / Path(media).name
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(staging / media), source)
                placed.append(source)
            project_id = dub_from_project(
                session, project, voices, lambda new: project_dir(data_dir, new), source
            )
            root = project_dir(data_dir, project_id)
            placed.append(root)
        else:
            script_file = staging / SCRIPT
            if not script_file.is_file():
                raise ProjectRefused("a book project needs script.txt")
            project_id = book_from_project(
                session, project, script_file.read_text("utf-8"), voices
            )
            root = book_dir(data_dir, project_id)
            placed.append(root)
            cover = project["book"].get("cover_media")
            if cover:
                target = root / f"cover{Path(cover).suffix}"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(staging / cover), target)
                row = session.get(BookProject, project_id)
                if row is not None:
                    row.cover_path = str(target)
        audio = _place(staging, "audio", root)
    return ImportResult(kind, project_id, created, reused, audio)
