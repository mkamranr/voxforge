"""Route classes (ADR-029), declared beside each route.

Every endpoint is marked with :func:`access`. The gate reads the mark from the
matched route's endpoint, so HTTP and WebSocket routes are treated alike. An
unmarked route is refused when the backend is exposed, and a test over every
router fails if any route is unmarked.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Final, TypeVar

__all__ = ["AccessClass", "access", "access_of"]

_ATTRIBUTE: Final[str] = "__voxforge_access__"

_Endpoint = TypeVar("_Endpoint", bound=Callable[..., object])


class AccessClass(StrEnum):
    """What a credential must be to reach a route when exposed."""

    #: Liveness only. Reachable without a credential; reveals nothing.
    OPEN = "open"
    #: Using the studio: speak, listen, read, edit a project. The share PIN
    #: reaches these.
    CONSUMPTION = "consumption"
    #: Host paths, settings, models, voices, deletes, debug: RCE-class in
    #: spec section 7's words. The API key only.
    ADMINISTRATION = "administration"


def access(kind: AccessClass) -> Callable[[_Endpoint], _Endpoint]:
    """Mark an endpoint with its class. Apply below the route decorator."""

    def mark(endpoint: _Endpoint) -> _Endpoint:
        setattr(endpoint, _ATTRIBUTE, kind)
        return endpoint

    return mark


def access_of(endpoint: object) -> AccessClass | None:
    """The class an endpoint was marked with, or None."""
    kind = getattr(endpoint, _ATTRIBUTE, None)
    return kind if isinstance(kind, AccessClass) else None
