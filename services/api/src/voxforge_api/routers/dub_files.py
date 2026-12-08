"""Getting media in and out of the container: uploads and finished dubs.

M5 left a gap: the api container sees the host's files only through a
read-only bind mount, and its exports sit on a named volume nobody can browse.
These routes close it from the API side rather than with a second writable
mount (the M6 plan's amendment).

**Uploads are named by the server.** The client's filename is never part of
the path, so nothing it sends can traverse out of the uploads folder or
collide with another upload. Only the extension is kept, from an allow-list,
because ffprobe and the stage-9 container choice both read it.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_core.audio.provenance import manifest_path_for
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.paths import safe_join

__all__ = ["router"]

router = APIRouter(prefix="/v1/dubs", tags=["dubbing"])

#: Containers ffmpeg reads that a dub can start from. Anything else is
#: refused at upload rather than accepted and then refused at stage 1.
ALLOWED_SUFFIXES = frozenset(
    {
        ".mp4",
        ".m4v",
        ".mov",
        ".mkv",
        ".webm",
        ".avi",
        ".wav",
        ".mp3",
        ".m4a",
        ".flac",
        ".ogg",
        ".aac",
    }
)

_CHUNK = 1024 * 1024


class Uploaded(BaseModel):
    """Where an upload landed. Pass ``source_path`` to ``POST /v1/dubs``."""

    source_path: str
    size_bytes: int
    original_name: str


@router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file to dub",
)
@access(AccessClass.CONSUMPTION)
async def upload(
    file: Annotated[UploadFile, File()], resources: ResourcesDep
) -> Uploaded:
    """Stream a file into the uploads folder, refusing it past the size cap."""
    original = file.filename or "upload"
    suffix = Path(original).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"cannot dub a {suffix or 'file without an extension'}; expected "
            f"one of {', '.join(sorted(ALLOWED_SUFFIXES))}",
        )

    settings = resources.settings
    folder = settings.uploads_dir
    folder.mkdir(parents=True, exist_ok=True)
    destination = safe_join(folder, f"{uuid.uuid4().hex}{suffix}")
    partial = destination.with_name(f".{destination.name}.part")

    written = 0
    try:
        with partial.open("wb") as handle:
            while chunk := await file.read(_CHUNK):
                written += len(chunk)
                if written > settings.max_upload_bytes:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        f"larger than the {settings.max_upload_bytes} byte "
                        "limit; put the file in the media folder instead",
                    )
                handle.write(chunk)
        if written == 0:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "empty file")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)

    return Uploaded(
        source_path=str(destination), size_bytes=written, original_name=original
    )


def _output(resources: ResourcesDep, dub_id: str) -> tuple[Path, str]:
    """The finished file for a dub, and the name to offer it under."""
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such dub")
        recorded = project.output_path
        label = project.source_label

    if recorded is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "this dub has no output yet: it is still running, failed, or has "
            "no voice (subtitles only)",
        )
    path = Path(recorded)
    # Only ever serve from the exports folder, whatever the row says.
    exports = resources.settings.exports_dir.resolve()
    if not path.resolve().is_relative_to(exports) or not path.is_file():
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "the dubbed file is no longer there"
        )
    return path, f"{Path(label).stem}{''.join(path.suffixes[-2:])}"


@router.get("/{dub_id}/output", summary="Download the dubbed file")
@access(AccessClass.CONSUMPTION)
def download_output(dub_id: str, resources: ResourcesDep) -> FileResponse:
    """The muxed file stage 9 wrote."""
    path, name = _output(resources, dub_id)
    with session_scope(resources.db) as session:
        project = session.get(Dub, dub_id)
        stale = bool(project and project.export_stale)
    # Served either way: an older dub beats none. The header says which.
    return FileResponse(
        path, filename=name, headers={"X-Export-Stale": "true" if stale else "false"}
    )


@router.get(
    "/{dub_id}/output/provenance", summary="The dubbed file's provenance manifest"
)
@access(AccessClass.CONSUMPTION)
def download_provenance(dub_id: str, resources: ResourcesDep) -> FileResponse:
    """Who and what made the dub's voice, and whether it is watermarked."""
    path, name = _output(resources, dub_id)
    manifest = manifest_path_for(path)
    if not manifest.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no provenance manifest")
    return FileResponse(
        manifest,
        media_type="application/json",
        filename=f"{name}{manifest.name[len(path.name) :]}",
    )
