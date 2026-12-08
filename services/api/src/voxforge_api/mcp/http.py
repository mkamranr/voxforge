"""``/mcp`` over Streamable HTTP, behind the gate and the Host allowlist.

The SDK's transport is an ASGI app, not a FastAPI route, so the app-wide gate
dependency never sees it. :class:`GatedEndpoint` runs the same ``gate``
itself, with ``/mcp`` classed as administration: when the backend is exposed,
``transcribe`` and ``dub_video`` read host paths, and only the API key
reaches them (ADR-028, ADR-029).

On loopback the SDK checks ``Host`` and ``Origin`` against DNS rebinding:
loopback names with this backend's port, plus ``VOXFORGE_MCP_ALLOWED_HOSTS``.
Exposed, the API key already stops a rebinding page, which cannot know it,
and the names a LAN client uses are not knowable in advance, so the check is
left to the key.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import FastAPI, HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from voxforge_api.access import AccessClass, access
from voxforge_api.access.gate import gate
from voxforge_core import Settings

__all__ = ["MCP_PATH", "GatedEndpoint", "install", "transport_security"]

MCP_PATH: Final = "/mcp"
_LOOPBACK: Final = ("127.0.0.1", "localhost", "[::1]")


def transport_security(settings: Settings) -> TransportSecuritySettings:
    """The Host and Origin allowlist for this backend's settings."""
    if settings.expose:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    port = settings.port
    hosts = [f"{name}:{port}" for name in _LOOPBACK]
    hosts.extend(settings.mcp_allowed_hosts)
    origins = [f"http://{name}:{port}" for name in _LOOPBACK]
    origins.extend(f"http://{host}" for host in settings.mcp_allowed_hosts)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )


class GatedEndpoint:
    """The SDK's transport, entered only through the access gate."""

    def __init__(self, transport: StreamableHTTPASGIApp) -> None:
        """Wrap ``transport``."""
        self.transport = transport

    @property
    def endpoint(self) -> GatedEndpoint:
        """Itself: the gate reads the class from ``scope["route"].endpoint``."""
        return self

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Gate the request, then hand it to the transport."""
        scope["route"] = self
        try:
            await gate(HTTPConnection(scope))
        except HTTPException as refusal:
            response = JSONResponse(
                {"detail": refusal.detail},
                status_code=refusal.status_code,
                headers=refusal.headers,
            )
            await response(scope, receive, send)
            return
        await self.transport(scope, receive, send)


def install(app: FastAPI, server: MCPServer, settings: Settings) -> None:
    """Add ``/mcp`` to ``app`` and run its sessions for the app's lifetime."""
    server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        transport_security=transport_security(settings),
    )
    manager = server.session_manager
    endpoint = GatedEndpoint(StreamableHTTPASGIApp(manager))
    route = Route(MCP_PATH, endpoint=endpoint, methods=["GET", "POST", "DELETE"])
    access(AccessClass.ADMINISTRATION)(endpoint)
    app.router.routes.append(route)

    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        # The app's own lifespan yields no state, so there is none to pass on.
        async with manager.run(), previous(application):
            yield

    app.router.lifespan_context = lifespan
