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
import subprocess
from collections.abc import Iterator
from typing import Any

import pytest
from compose_stack import PROJECT, ROOT, Stack, _free_port, wait_until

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


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    media = tmp_path_factory.mktemp("media")
    running = Stack(_free_port(), media)
    running.compose("up", "-d", "--build", "--wait", timeout=1800)
    try:
        assert wait_until(running.healthy), "api never answered /healthz"
        yield running
    finally:
        # Kept for CI to print on failure: after `down` there is nothing to read.
        logs = running.compose("logs", "--no-color", "--timestamps", check=False)
        (ROOT / "container-logs.txt").write_text(logs, encoding="utf-8")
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
            # Dubs transcribe with Whisper base; there is no per-dub choice.
            ("whisper", "base"),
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

    def _dub(
        self, stack: Stack, clip: str, voice: str, *, inside: bool = False
    ) -> dict[str, Any]:
        created = stack.http(
            "POST",
            "/v1/dubs",
            {
                "source_path": clip,
                "target_language": "de",
                "source_language": "en",
                "voice_profile_id": voice,
            },
            inside=inside,
        )

        def finished() -> bool:
            job = stack.http("GET", f"/v1/jobs/{created['job_id']}", inside=inside)
            state = job["state"]
            return state in {"succeeded", "failed", "cancelled"}

        assert wait_until(finished, timeout=900)
        job = stack.http("GET", f"/v1/jobs/{created['job_id']}", inside=inside)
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

    def test_the_same_dub_offline_says_the_same_thing(
        self, stack: Stack, clip: str, thorsten: str
    ) -> None:
        """Spec §9: with models installed, nothing in a dub needs the network.

        Not byte-identical audio: Piper samples noise, so two syntheses of one
        sentence differ. Transcription and translation are deterministic, so
        the subtitles must match exactly, and the offline output must be a
        real, watermarked video.
        """
        online_id = self._dub(stack, clip, thorsten)["id"]
        online = stack.fetch(f"/v1/dubs/{online_id}/subtitles")
        egress, api = f"{PROJECT}_egress", f"{PROJECT}-api-1"
        subprocess.run(  # noqa: S603
            ["docker", "network", "disconnect", egress, api],  # noqa: S607
            check=True,
        )
        try:
            # Over the container's loopback: the published port went with the
            # network.
            offline_id = self._dub(stack, clip, thorsten, inside=True)["id"]
            base = f"/v1/dubs/{offline_id}"
            offline = stack.fetch(f"{base}/subtitles", inside=True)
            video = stack.fetch(f"{base}/output", inside=True)
            provenance = json.loads(
                stack.fetch(f"{base}/output/provenance", inside=True)
            )
        finally:
            subprocess.run(  # noqa: S603
                ["docker", "network", "connect", egress, api],  # noqa: S607
                check=False,
            )
        assert offline == online
        assert video[4:8] == b"ftyp", "not an MP4"
        assert provenance["watermark"]["present"] is True
