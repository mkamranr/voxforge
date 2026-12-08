"""The compose stack, for real (ADR-018).

Opt-in: ``VOXFORGE_DOCKER_TESTS=1`` and a Docker daemon that runs Linux
containers. CI runs this on Linux only -- GitHub's macOS and Windows runners
cannot run Linux containers, which ADR-018 records as a cost.

One stack per module, under its own compose project name and a free port, torn
down with its volume however the module ends. The tests that need model
weights are marked ``requires_network``; the rest prove the boundary and the
crash behaviour with no downloads at all.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "voxforge-it"
#: Every engine service in compose.yaml. Listed rather than derived, so a new
#: engine is a deliberate addition to what these tests hold to the boundary.
ENGINE_SERVICES = ("engine-piper", "engine-whisper", "engine-opusmt", "engine-diarize")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("VOXFORGE_DOCKER_TESTS") != "1"
        or shutil.which("docker") is None,
        reason="set VOXFORGE_DOCKER_TESTS=1 on a host with Docker to run",
    ),
]

#: A gateway kills its own engine children this way in the crash test. Python,
#: because the slim image has no pgrep.
_KILL_GATEWAY = (
    "import os, signal\n"
    "for pid in filter(str.isdigit, os.listdir('/proc')):\n"
    "    if int(pid) == os.getpid():\n"
    "        continue\n"
    "    try:\n"
    "        cmd = open(f'/proc/{pid}/cmdline', 'rb').read()\n"
    "    except OSError:\n"
    "        continue\n"
    "    if b'voxforge_engine_gateway' in cmd:\n"
    "        os.kill(int(pid), signal.SIGKILL)\n"
)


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


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    media = tmp_path_factory.mktemp("media")
    running = Stack(_free_port(), media)
    running.compose("up", "-d", "--build", "--wait", timeout=1800)
    try:
        assert wait_until(running.healthy), "api never answered /healthz"
        yield running
    finally:
        running.compose("down", "-v", "--remove-orphans", check=False)


class TestBoundary:
    def test_the_api_answers_on_the_published_port(self, stack: Stack) -> None:
        assert stack.http("GET", "/healthz") is not None

    def test_the_publish_is_loopback_only(self, stack: Stack) -> None:
        published = stack.compose("port", "api", str(stack.port)).strip()
        assert published == f"127.0.0.1:{stack.port}"

    @pytest.mark.parametrize("engine", ENGINE_SERVICES)
    def test_engines_publish_nothing(self, stack: Stack, engine: str) -> None:
        assert stack.published_ports(engine) == []

    @pytest.mark.parametrize("engine", ENGINE_SERVICES)
    def test_engines_have_no_route_out(self, stack: Stack, engine: str) -> None:
        """Spec §9's offline guarantee, structural rather than tested-for."""
        probe = stack.run(
            engine,
            "python",
            "-c",
            "import socket; socket.create_connection(('1.1.1.1', 443), timeout=5)",
        )
        assert probe.returncode != 0

    @pytest.mark.parametrize("engine", ENGINE_SERVICES)
    def test_engines_report_healthy(self, stack: Stack, engine: str) -> None:
        assert wait_until(lambda: stack.health_of(engine) == "healthy")

    def test_nothing_runs_as_root(self, stack: Stack) -> None:
        for service in ("api", *ENGINE_SERVICES):
            assert stack.run(service, "id", "-u").stdout.strip() == "10001", service


class TestCrashes:
    def test_a_killed_engine_container_comes_back_and_the_api_survives(
        self, stack: Stack
    ) -> None:
        stack.run("engine-piper", "python", "-c", _KILL_GATEWAY)
        assert stack.healthy(), "an engine crash reached the api"
        assert wait_until(lambda: stack.health_of("engine-piper") == "healthy")


@pytest.mark.requires_network
class TestWorkloads:
    """Real engines, real weights. Downloads roughly 200 MB once per run."""

    @pytest.fixture(scope="class")
    @classmethod
    def voice(cls, stack: Stack) -> str:
        for engine, key in (("piper", "en_US-lessac-medium"), ("whisper", "tiny.en")):
            installed = stack.run("api", "voxforge", "models", "install", engine, key)
            assert installed.returncode == 0, installed.stderr
        profile = stack.http(
            "POST",
            "/v1/voices",
            {
                "name": "Narrator",
                "engine_id": "piper",
                "engine_voice_id": "en_US-lessac-medium",
                "consent_class": "licensed",
                "consent_reference": "Blizzard Challenge 2011 corpus",
            },
        )
        return str(profile["id"])

    def test_synthesis_and_transcription_cross_the_engine_containers(
        self, stack: Stack, voice: str
    ) -> None:
        take = stack.http(
            "POST",
            "/v1/synthesize",
            {"profile_id": voice, "text": "Hello from inside a container."},
        )
        audio = f"/data/takes/{take['id']}.wav"
        heard = stack.run(
            "api", "voxforge", "--json", "transcribe", audio, "--model", "tiny.en"
        )
        assert heard.returncode == 0, heard.stderr
        assert "container" in heard.stdout.lower()

    def test_a_killed_api_resumes_its_job_after_restart(
        self, stack: Stack, voice: str
    ) -> None:
        """Gap G3 across a container restart: the last stage, not the start."""
        text = " ".join(f"This is sentence number {n}." for n in range(1, 41))
        job = stack.http(
            "POST",
            "/v1/jobs",
            {"kind": "synthesize", "request": {"profile_id": voice, "text": text}},
        )

        def some_items_done() -> bool:
            stages = stack.http("GET", f"/v1/jobs/{job['id']}")["stages"]
            return any(stage["items_done"] >= 2 for stage in stages)

        assert wait_until(some_items_done, timeout=300)
        stack.compose("kill", "api")
        stack.compose("up", "-d", "--wait", "api")
        assert wait_until(stack.healthy)

        def finished() -> bool:
            return stack.http("GET", f"/v1/jobs/{job['id']}")["state"] in {
                "succeeded",
                "failed",
                "cancelled",
            }

        assert wait_until(finished, timeout=600)
        final = stack.http("GET", f"/v1/jobs/{job['id']}")
        assert final["state"] == "succeeded", final.get("error")
        events = stack.http("GET", f"/v1/jobs/{job['id']}/events")
        assert any(event["type"] == "job.recovered" for event in events)


@pytest.mark.requires_network
class TestDubbing:
    """A real clip through all nine stages, then again with the network cut.

    Downloads Opus-MT en-de and a German voice (about 340 MB) on top of the
    workload class's models.
    """

    @pytest.fixture(scope="class")
    @classmethod
    def clip(cls, stack: Stack) -> str:
        """English speech in an mpeg4 video, made inside the api container."""
        for engine, key in (
            ("piper", "en_US-lessac-medium"),
            ("piper", "de_DE-thorsten-medium"),
            ("whisper", "tiny.en"),
            ("opusmt", "en-de"),
            # The dub below detects its speakers, as every dub does by default.
            ("diarize", "pyannote-seg3-campplus"),
        ):
            installed = stack.run("api", "voxforge", "models", "install", engine, key)
            assert installed.returncode == 0, installed.stderr
        narrator = stack.http(
            "POST",
            "/v1/voices",
            {
                "name": "Speaker",
                "engine_id": "piper",
                "engine_voice_id": "en_US-lessac-medium",
                "consent_class": "licensed",
                "consent_reference": "Blizzard Challenge 2011 corpus",
            },
        )
        take = stack.http(
            "POST",
            "/v1/synthesize",
            {
                "profile_id": narrator["id"],
                "text": "The children are playing in the garden. It is a sunny day.",
            },
        )
        source = "/data/media/uploads/clip.mp4"
        made = stack.run(
            "api",
            "sh",
            "-c",
            "mkdir -p /data/media/uploads && /opt/ffmpeg/ffmpeg -v error -y "
            "-f lavfi -i testsrc=size=320x240:rate=25 "
            f"-i /data/takes/{take['id']}.wav -c:v mpeg4 -c:a aac -shortest {source}",
        )
        assert made.returncode == 0, made.stderr
        return source

    @pytest.fixture(scope="class")
    @classmethod
    def thorsten(cls, stack: Stack, clip: str) -> str:
        profile = stack.http(
            "POST",
            "/v1/voices",
            {
                "name": "Thorsten",
                "engine_id": "piper",
                "engine_voice_id": "de_DE-thorsten-medium",
                "consent_class": "licensed",
                "consent_reference": "Thorsten-Voice, CC0",
            },
        )
        return str(profile["id"])

    def _dub(self, stack: Stack, clip: str, voice: str) -> dict[str, Any]:
        created = stack.http(
            "POST",
            "/v1/dubs",
            {
                "source_path": clip,
                "target_language": "de",
                "source_language": "en",
                "voice_profile_id": voice,
            },
        )

        def finished() -> bool:
            state = stack.http("GET", f"/v1/jobs/{created['job_id']}")["state"]
            return state in {"succeeded", "failed", "cancelled"}

        assert wait_until(finished, timeout=900)
        job = stack.http("GET", f"/v1/jobs/{created['job_id']}")
        assert job["state"] == "succeeded", job.get("error")
        return dict(created)

    def test_a_clip_comes_back_dubbed_with_subtitles_and_provenance(
        self, stack: Stack, clip: str, thorsten: str
    ) -> None:
        created = self._dub(stack, clip, thorsten)

        video = stack.fetch(f"/v1/dubs/{created['id']}/output")
        assert video[4:8] == b"ftyp", "not an MP4"
        subtitles = stack.fetch(f"/v1/dubs/{created['id']}/subtitles").decode()
        assert "-->" in subtitles
        provenance = json.loads(
            stack.fetch(f"/v1/dubs/{created['id']}/output/provenance")
        )
        assert provenance["watermark"]["present"] is True
        assert provenance["generator"]["voice"] == "de_DE-thorsten-medium"

    def test_the_same_dub_offline_is_byte_identical(
        self, stack: Stack, clip: str, thorsten: str
    ) -> None:
        """Spec §9: with models installed, nothing in a dub needs the network."""
        online = stack.fetch(
            f"/v1/dubs/{self._dub(stack, clip, thorsten)['id']}/output"
        )
        egress, api = f"{PROJECT}_egress", f"{PROJECT}-api-1"
        subprocess.run(  # noqa: S603
            ["docker", "network", "disconnect", egress, api],  # noqa: S607
            check=True,
        )
        try:
            offline_id = self._dub(stack, clip, thorsten)["id"]
            offline = stack.fetch(f"/v1/dubs/{offline_id}/output")
        finally:
            subprocess.run(  # noqa: S603
                ["docker", "network", "connect", egress, api],  # noqa: S607
                check=False,
            )
        assert offline == online
