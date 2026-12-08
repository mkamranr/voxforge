"""The compose stack the container tests drive (ADR-018).

A helper for ``test_containers.py``, kept apart so that file holds the tests
and stays under the 400-line rule. Not collected: no ``test_`` prefix.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "voxforge-it"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Stack:
    """A running compose project and the means to poke it."""

    def __init__(self, port: int, media: Path) -> None:
        """Address the stack on ``port``, with ``media`` as the host folder."""
        self.port = port
        self.env = {
            **os.environ,
            "VOXFORGE_PORT": str(port),
            "VOXFORGE_MEDIA_DIR": str(media),
        }

    def compose(self, *args: str, check: bool = True, timeout: float = 900) -> str:
        result = subprocess.run(  # noqa: S603
            ["docker", "compose", "-p", PROJECT, *args],  # noqa: S607
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if check and result.returncode != 0:
            raise AssertionError(
                f"docker compose {' '.join(args)} failed:\n{result.stderr}"
            )
        return result.stdout

    def run(self, service: str, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603
            ["docker", "compose", "-p", PROJECT, "exec", "-T", service, *argv],  # noqa: S607
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )

    def http(self, method: str, path: str, body: object | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.loads(response.read() or b"null")

    def fetch(self, path: str) -> bytes:
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=60) as response:
            return bytes(response.read())

    def healthy(self) -> bool:
        try:
            self.http("GET", "/healthz")
        except (urllib.error.URLError, ConnectionError, OSError):
            return False
        return True

    def health_of(self, service: str) -> str:
        raw = self.compose("ps", "--format", "json", service)
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        return str(rows[0].get("Health", "")) if rows else ""

    def published_ports(self, service: str) -> list[int]:
        """Host ports the service publishes, from Docker's own record.

        Not `compose port`: what it prints for a port that is not published
        has changed between releases (empty, ":0", "invalid IP:0").
        """
        raw = self.compose("ps", "--format", "json", service)
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        assert rows, f"{service} is not running"
        return [
            int(publisher["PublishedPort"])
            for row in rows
            for publisher in row.get("Publishers") or []
            if publisher.get("PublishedPort")
        ]


def wait_until(predicate: Callable[[], bool], timeout: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(1.0)
    return False
