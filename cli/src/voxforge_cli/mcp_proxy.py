"""MCP messages between this process's stdio and a backend's ``/mcp``.

Both ends are the SDK's own transports, so framing, sessions and the
protocol's versions are handled by them; this only moves messages across.
When either side closes, so does the other.
"""

from __future__ import annotations

import sys
from typing import Any

import anyio
import httpx2
from mcp.client.streamable_http import streamable_http_client
from mcp.server.stdio import stdio_server

__all__ = ["proxy"]


async def _pump(source: Any, sink: Any, scope: anyio.CancelScope) -> None:
    async for message in source:
        if isinstance(message, Exception):
            # A transport error, not a message: report it where the agent's
            # logs are, and keep the session up.
            print(f"voxforge mcp: {message}", file=sys.stderr)
            continue
        await sink.send(message)
    scope.cancel()


async def proxy(url: str, headers: dict[str, str]) -> None:
    """Run until the agent or the backend goes away."""
    timeout = httpx2.Timeout(30.0, read=300.0)
    async with (
        httpx2.AsyncClient(headers=headers, timeout=timeout) as http,
        streamable_http_client(url, http_client=http) as (remote_in, remote_out),
        stdio_server() as (local_in, local_out),
        anyio.create_task_group() as group,
    ):
        group.start_soon(_pump, local_in, remote_out, group.cancel_scope)
        group.start_soon(_pump, remote_in, local_out, group.cancel_scope)
