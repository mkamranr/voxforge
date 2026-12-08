"""Turning the share PIN on and off (spec section 7, ADR-029).

Administration routes: only the API key, or a closed local backend, reaches
them. The PIN appears once, in the response that made it, and is never
readable afterwards.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from voxforge_api.access import AccessClass, Sharing, access
from voxforge_core import Settings

router = APIRouter(prefix="/v1/sharing", tags=["sharing"])


class SharingRead(BaseModel):
    """Whether the backend is exposed and sharing is on. Never the PIN."""

    exposed: bool = Field(description="Reachable beyond loopback (ADR-029).")
    enabled: bool = Field(description="A share PIN is currently set.")


class SharingCreated(BaseModel):
    """The new PIN, shown once."""

    pin: str = Field(pattern=r"^\d{6}$")


def _state(request: Request) -> tuple[Settings, Sharing]:
    return request.app.state.settings, request.app.state.sharing


@router.get("", response_model=SharingRead, summary="Sharing status")
@access(AccessClass.ADMINISTRATION)
def read(request: Request) -> SharingRead:
    """Whether sharing is on. The PIN itself is not readable."""
    settings, sharing = _state(request)
    return SharingRead(exposed=settings.expose, enabled=sharing.enabled)


@router.post(
    "",
    response_model=SharingCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Turn sharing on with a new PIN",
)
@access(AccessClass.ADMINISTRATION)
def enable(request: Request) -> SharingCreated:
    """Make a new PIN, replacing any previous one, and return it once."""
    settings, sharing = _state(request)
    if not settings.expose:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "the backend is not exposed, so a PIN would reach nobody; "
                "start it with VOXFORGE_EXPOSE=1 and an API key first"
            ),
        )
    return SharingCreated(pin=sharing.enable())


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Turn sharing off")
@access(AccessClass.ADMINISTRATION)
def disable(request: Request) -> Response:
    """Forget the PIN. Requests presenting it are refused from now on."""
    _settings, sharing = _state(request)
    sharing.disable()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
