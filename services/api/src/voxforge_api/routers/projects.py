"""Export and open ``.voxproj`` files (ADR-030).

What Export project and Open project in the app call.

Export is a read, and the share PIN reaches it. Import creates voices and
projects from someone else's file, so it is an administration route.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Final, Literal

import anyio
from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_core.projects import (
    ProjectRefused,
    export_project,
    import_limits,
    import_project,
)

router = APIRouter(prefix="/v1/projects", tags=["projects"])

_CHUNK: Final = 1024 * 1024


class ProjectOpened(BaseModel):
    """What opening a file made."""

    kind: str
    id: str
    voices_created: int
    voices_reused: int
    audio_files: int


@router.get("/{kind}/{project_id}/export", summary="Export a project")
@access(AccessClass.CONSUMPTION)
async def export(
    kind: Literal["dub", "book"],
    project_id: str,
    resources: ResourcesDep,
    lean: bool = False,
) -> FileResponse:
    """Write the project to the exports folder and send it."""
    settings = resources.settings
    target = settings.exports_dir / "projects" / f"{kind}-{project_id}.voxproj"

    def write() -> None:
        export_project(
            resources.db, settings.data_dir, kind, project_id, target, lean=lean
        )

    try:
        await anyio.to_thread.run_sync(write)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    return FileResponse(
        target,
        media_type="application/zip",
        filename=f"{kind}-{project_id}{'-lean' if lean else ''}.voxproj",
    )


@router.post("/import", status_code=status.HTTP_201_CREATED, summary="Open a .voxproj")
@access(AccessClass.ADMINISTRATION)
async def import_file(
    file: Annotated[UploadFile, File()], resources: ResourcesDep
) -> ProjectOpened:
    """Open an uploaded project; voices keep the consent they were exported with."""
    settings = resources.settings
    name = Path(file.filename or "project.voxproj").name
    settings.scratch_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="voxproj-upload-", dir=settings.scratch_dir
    ) as scratch:
        path = Path(scratch) / (
            name if name.endswith(".voxproj") else "project.voxproj"
        )
        written = 0
        with path.open("wb") as handle:
            while chunk := await file.read(_CHUNK):
                written += len(chunk)
                if written > 2 * settings.max_upload_bytes:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE, "the project is too large"
                    )
                handle.write(chunk)

        def open_it() -> ProjectOpened:
            result = import_project(
                resources.db, settings.data_dir, path, import_limits(settings)
            )
            return ProjectOpened(
                kind=result.kind,
                id=result.project_id,
                voices_created=result.voices_created,
                voices_reused=result.voices_reused,
                audio_files=result.audio_files,
            )

        try:
            return await anyio.to_thread.run_sync(open_it)
        except ProjectRefused as error:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
            ) from error
