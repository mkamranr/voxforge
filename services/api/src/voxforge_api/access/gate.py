"""The gate every request passes (ADR-029).

Installed as an application-wide dependency, so it runs for every route,
WebSockets included, after the router has matched one. Closed, it records
that the request is local and lets it through. Exposed, it asks for a
credential:

- the API key, ``Authorization: Bearer <key>``, reaches every route;
- the share PIN, ``X-VoxForge-PIN``, reaches consumption routes only.

Browsers cannot set headers on a WebSocket, so there the credential is
offered as a subprotocol, ``voxforge.key.<key>`` or ``voxforge.pin.<pin>``,
beside ``voxforge``, which the server selects (see :func:`accept`). A key in
a URL would end up in logs; a subprotocol does not.
"""

from __future__ import annotations

import hmac
from typing import Final

from fastapi import HTTPException, WebSocket, WebSocketException, status
from fastapi.requests import HTTPConnection

from voxforge_api.access.classes import AccessClass, access_of
from voxforge_api.access.sharing import PinCheck, Sharing
from voxforge_core import Settings

__all__ = ["CREDENTIAL_SCOPE_KEY", "SUBPROTOCOL", "accept", "gate"]

#: Where the gate leaves what it found: "local", "key", "pin" or None.
CREDENTIAL_SCOPE_KEY: Final[str] = "voxforge.credential"

#: The subprotocol a WebSocket server selects when the client offers it.
SUBPROTOCOL: Final[str] = "voxforge"
_KEY_PREFIX: Final[str] = "voxforge.key."
_PIN_PREFIX: Final[str] = "voxforge.pin."
PIN_HEADER: Final[str] = "x-voxforge-pin"


def _offered(connection: HTTPConnection) -> tuple[str | None, str | None]:
    """The key and the PIN the client presented, if any."""
    key: str | None = None
    pin: str | None = connection.headers.get(PIN_HEADER)
    authorization = connection.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        key = value.strip()
    for protocol in connection.scope.get("subprotocols", []) or []:
        if protocol.startswith(_KEY_PREFIX):
            key = key or protocol.removeprefix(_KEY_PREFIX)
        elif protocol.startswith(_PIN_PREFIX):
            pin = pin or protocol.removeprefix(_PIN_PREFIX)
    return key, pin


def _refuse(connection: HTTPConnection, code: int, detail: str) -> Exception:
    if connection.scope["type"] == "websocket":
        # 1008: policy violation. The reason is for the client's console.
        return WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason=detail)
    headers = {"WWW-Authenticate": "Bearer"} if code == 401 else None
    return HTTPException(status_code=code, detail=detail, headers=headers)


async def gate(connection: HTTPConnection) -> None:
    """Let the request through, or refuse it with the reason."""
    settings: Settings = connection.app.state.settings
    if not settings.expose:
        connection.scope[CREDENTIAL_SCOPE_KEY] = "local"
        return

    route = connection.scope.get("route")
    kind = access_of(getattr(route, "endpoint", None))
    if kind is None:
        # Deny by default: a route nobody classed is not reachable exposed.
        raise _refuse(connection, 403, "this route has no access class")

    key, pin = _offered(connection)
    expected = settings.api_key.get_secret_value() if settings.api_key else None
    if key is not None and expected is not None:
        if hmac.compare_digest(key.encode(), expected.encode()):
            connection.scope[CREDENTIAL_SCOPE_KEY] = "key"
            return
        raise _refuse(connection, 401, "the API key is not valid")

    connection.scope[CREDENTIAL_SCOPE_KEY] = None
    if kind is AccessClass.OPEN:
        return

    if pin is not None:
        sharing: Sharing = connection.app.state.sharing
        peer = connection.client.host if connection.client else "unknown"
        outcome = sharing.check(peer, pin)
        if outcome == PinCheck.LOCKED:
            raise _refuse(
                connection, 429, "too many wrong PINs; wait a minute and try again"
            )
        if outcome == PinCheck.REJECTED:
            raise _refuse(connection, 401, "the share PIN is not valid")
        if kind is AccessClass.ADMINISTRATION:
            raise _refuse(
                connection,
                403,
                "the share PIN does not reach administration routes; use the API key",
            )
        connection.scope[CREDENTIAL_SCOPE_KEY] = "pin"
        return

    raise _refuse(connection, 401, "this backend is shared: send the API key or PIN")


async def accept(websocket: WebSocket) -> None:
    """Accept a WebSocket, selecting ``voxforge`` if the client offered it.

    A browser that offers subprotocols closes the connection unless the
    server selects one of them. The credential subprotocols are never
    selected: selecting one would echo the key back in a header.
    """
    offered = websocket.scope.get("subprotocols", []) or []
    await websocket.accept(subprotocol=SUBPROTOCOL if SUBPROTOCOL in offered else None)
