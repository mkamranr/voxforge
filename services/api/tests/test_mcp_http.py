"""``/mcp`` over Streamable HTTP, on a real socket (ADR-028, ADR-029).

A real server rather than the test client, because the SDK's HTTP client
opens its own connections. Loopback: the Host allowlist refuses a rebound
name. Exposed: only the API key reaches ``/mcp``; the share PIN does not.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
import uvicorn
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp_types import Implementation

from voxforge_core import Settings

KEY = "k" * 40
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "probe", "version": "1"},
    },
}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def _serve(settings: Settings) -> Iterator[str]:
    from voxforge_api.app import create_app

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings=settings),
            host="127.0.0.1",
            port=settings.port,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if time.monotonic() > deadline:  # pragma: no cover - a broken start
            raise RuntimeError("the server did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{settings.port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture
def loopback(tmp_path: Path) -> Iterator[str]:
    yield from _serve(
        Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            manage_worker=False,
            port=_free_port(),
        )
    )


@pytest.fixture
def exposed(tmp_path: Path) -> Iterator[str]:
    yield from _serve(
        Settings(
            _env_file=None,
            data_dir=tmp_path / "data",
            manage_worker=False,
            port=_free_port(),
            expose=True,
            api_key=KEY,
        )
    )


class TestLoopback:
    async def test_an_agent_connects_by_url(self, loopback: str) -> None:
        async with Client(
            f"{loopback}/mcp", client_info=Implementation(name="agent", version="1")
        ) as session:
            tools = (await session.list_tools()).tools
        assert len(tools) == 7

    async def test_an_agent_connects_over_stdio(
        self, loopback: str, tmp_path: Path
    ) -> None:
        """``voxforge mcp`` as an agent launches it, proxying to the backend."""
        command = StdioServerParameters(
            command=sys.executable,
            args=["-m", "voxforge_cli", "mcp", "--url", f"{loopback}/mcp"],
            env={**os.environ, "VOXFORGE_DATA_DIR": str(tmp_path / "cli")},
        )
        async with Client(
            command, client_info=Implementation(name="stdio-agent", version="1")
        ) as session:
            result = await session.call_tool("list_voices", {})
        assert (result.structured_content or {})["you"] == "stdio-agent"

    def test_a_rebound_host_is_refused(self, loopback: str) -> None:
        response = httpx2.post(
            f"{loopback}/mcp",
            json=INITIALIZE,
            headers={**ACCEPT, "Host": "attacker.example"},
        )
        assert response.status_code == 421

    def test_a_foreign_origin_is_refused(self, loopback: str) -> None:
        response = httpx2.post(
            f"{loopback}/mcp",
            json=INITIALIZE,
            headers={**ACCEPT, "Origin": "http://attacker.example"},
        )
        assert response.status_code == 403


class TestExposed:
    def test_no_credential_is_401(self, exposed: str) -> None:
        response = httpx2.post(f"{exposed}/mcp", json=INITIALIZE, headers=ACCEPT)
        assert response.status_code == 401

    def test_the_share_pin_does_not_reach_mcp(self, exposed: str) -> None:
        bearer = {"Authorization": f"Bearer {KEY}"}
        pin = httpx2.post(f"{exposed}/v1/sharing", headers=bearer).json()["pin"]
        response = httpx2.post(
            f"{exposed}/mcp",
            json=INITIALIZE,
            headers={**ACCEPT, "X-VoxForge-PIN": pin},
        )
        assert response.status_code == 403

    async def test_the_api_key_reaches_mcp(self, exposed: str) -> None:
        async with (
            httpx2.AsyncClient(headers={"Authorization": f"Bearer {KEY}"}) as http,
            Client(
                streamable_http_client(f"{exposed}/mcp", http_client=http),
                client_info=Implementation(name="remote-agent", version="1"),
            ) as session,
        ):
            result = await session.call_tool("check_health", {})
        assert not result.is_error
