"""Health and readiness.

Consumed by the Tauri shell's sidecar bootstrap, which polls this endpoint until
the backend answers before showing the UI. Keep it cheap: no disk writes, no
model loading, no database. It must stay answerable while the process is busy.
"""

from __future__ import annotations

import platform
import sys
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from voxforge_api.version import __version__
from voxforge_core import Settings, get_settings

router = APIRouter(tags=["health"])

#: Process start, captured at import. Used for uptime rather than a global
#: mutable, so uptime is meaningful even if the app is recreated in tests.
_STARTED_AT = time.monotonic()


class HealthResponse(BaseModel):
    """The contract the Tauri shell and `voxforge doctor` depend on.

    Additive changes only. Removing or renaming a field breaks the sidecar
    bootstrap of an already-installed desktop shell during an update.
    """

    status: Literal["ok"] = Field(description="Liveness. Always 'ok' if served.")
    version: str = Field(description="Backend package version.")
    uptime_seconds: float = Field(ge=0.0)
    python_version: str = Field(description="e.g. '3.12.4'")
    platform: str = Field(description="e.g. 'darwin-x86_64'")
    data_dir: str = Field(description="Resolved absolute data directory.")


def _platform_tag() -> str:
    """A stable ``os-arch`` tag matching engine manifest ``platforms`` values."""
    return f"{sys.platform}-{platform.machine()}"


@router.get(
    "/healthz",
    response_model=HealthResponse,
    summary="Liveness probe",
    response_description="Backend is serving requests.",
)
async def healthz(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Report that the backend is alive, and what it is."""
    return HealthResponse(
        status="ok",
        version=__version__,
        uptime_seconds=round(time.monotonic() - _STARTED_AT, 3),
        python_version=platform.python_version(),
        platform=_platform_tag(),
        data_dir=str(settings.data_dir),
    )
