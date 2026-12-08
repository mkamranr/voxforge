"""The headless stack, exposed (spec section 7, ADR-029).

``compose.yaml`` with ``compose.headless.yaml`` over it: the api published on
every interface, and every request then needing a credential. These prove the
gates where they matter, in the container, from outside it:

- with no credential, everything but ``/healthz`` is refused;
- the API key reaches everything;
- a share PIN reaches consumption routes and not administration ones.

Opt-in, like ``test_containers.py``, whose images this reuses: no downloads.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import urllib.error
import urllib.request
from collections.abc import Iterator

import pytest
from compose_stack import ROOT, Stack, _free_port, wait_until

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("VOXFORGE_DOCKER_TESTS") != "1"
        or shutil.which("docker") is None,
        reason="set VOXFORGE_DOCKER_TESTS=1 on a host with Docker to run",
    ),
]

API_KEY = secrets.token_hex(32)


@pytest.fixture(scope="module")
def exposed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    media = tmp_path_factory.mktemp("media")
    running = Stack(
        _free_port(),
        media,
        project="voxforge-it-exposed",
        files=("compose.headless.yaml",),
        env={"VOXFORGE_API_KEY": API_KEY},
    )
    running.compose("up", "-d", "--build", "--wait", timeout=1800)
    try:
        assert wait_until(running.healthy), "api never answered /healthz"
        yield running
    finally:
        logs = running.compose("logs", "--no-color", "--timestamps", check=False)
        (ROOT / "container-logs-exposed.txt").write_text(logs, encoding="utf-8")
        running.compose("down", "-v", "--remove-orphans", check=False)


def _status(
    stack: Stack,
    method: str,
    path: str,
    *,
    key: str | None = None,
    pin: str | None = None,
    body: object | None = None,
) -> tuple[int, bytes]:
    headers = {"Content-Type": "application/json"}
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    if pin is not None:
        headers["X-VoxForge-PIN"] = pin
    request = urllib.request.Request(
        f"http://127.0.0.1:{stack.port}{path}",
        data=None if body is None else json.dumps(body).encode(),
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_the_api_is_published_beyond_loopback(exposed: Stack) -> None:
    raw = exposed.compose("ps", "--format", "json", "api")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    hosts = {p.get("URL") for row in rows for p in row.get("Publishers") or []}
    assert hosts & {"0.0.0.0", "::"}, hosts  # noqa: S104


def test_no_credential_reaches_only_liveness(exposed: Stack) -> None:
    assert _status(exposed, "GET", "/healthz")[0] == 200
    for path in ("/v1/jobs", "/v1/voices", "/v1/sharing"):
        code, _ = _status(exposed, "GET", path)
        assert code == 401, path


def test_a_wrong_key_is_refused(exposed: Stack) -> None:
    assert _status(exposed, "GET", "/v1/jobs", key="x" * 64)[0] == 401


def test_the_key_reaches_everything(exposed: Stack) -> None:
    for path in ("/v1/jobs", "/v1/voices", "/v1/sharing"):
        code, _ = _status(exposed, "GET", path, key=API_KEY)
        assert code == 200, path


def test_a_pin_reaches_consumption_and_not_administration(exposed: Stack) -> None:
    code, body = _status(exposed, "POST", "/v1/sharing", key=API_KEY)
    assert code == 201, body
    pin = json.loads(body)["pin"]

    for path in ("/v1/jobs", "/v1/voices"):
        assert _status(exposed, "GET", path, pin=pin)[0] == 200, path
    # Speech is consumption: past the gate, it fails on the missing voice.
    speech = {"model": "piper", "voice": "nobody", "input": "Hello."}
    code, _ = _status(exposed, "POST", "/v1/audio/speech", pin=pin, body=speech)
    assert code not in (401, 403), code

    for method, path in (
        ("GET", "/v1/sharing"),
        ("DELETE", "/v1/models/piper/en_US-lessac-medium"),
    ):
        code, body = _status(exposed, method, path, pin=pin)
        assert code == 403, (path, body)
        assert b"API key" in body

    assert _status(exposed, "GET", "/v1/jobs", pin="000000")[0] in (401, 429)

    assert _status(exposed, "DELETE", "/v1/sharing", key=API_KEY)[0] == 204
    assert _status(exposed, "GET", "/v1/jobs", pin=pin)[0] == 401
