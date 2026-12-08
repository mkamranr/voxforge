"""The MCP tools through the SDK's own client, in memory (ADR-028).

Each test connects as a named agent, as Claude Code or another client would,
to the server the app built. The engines are the fakes in ``api_fakes``.
Streamable HTTP, the gate and the Host allowlist are in ``test_mcp_http``.
"""

from __future__ import annotations

import base64
import io
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api_fakes import install_fakes
from fastapi.testclient import TestClient
from mcp import Client
from mcp_types import AudioContent, CallToolResult, Implementation, TextContent

from voxforge_core import Settings
from voxforge_core.audio import detect
from voxforge_core.audio.wav import AudioBuffer


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    from voxforge_api.app import create_app

    app = create_app(settings=settings)
    with TestClient(app) as running:
        install_fakes(app.state.resources)
        for name in ("Narrator", "Reviewer"):
            response = running.post(
                "/v1/voices",
                json={
                    "name": name,
                    "engine_id": "piper",
                    "engine_voice_id": "en_US-lessac-medium",
                    "consent_class": "synthetic",
                },
            )
            assert response.status_code == 201, response.text
        yield running


async def call(
    client: TestClient, agent: str, tool: str, arguments: dict[str, Any] | None = None
) -> CallToolResult:
    """Connect as ``agent`` and call one tool."""
    server = client.app.state.mcp  # type: ignore[attr-defined]
    async with Client(
        server, client_info=Implementation(name=agent, version="1.0")
    ) as session:
        return await session.call_tool(tool, arguments or {})


def text_of(result: CallToolResult) -> str:
    return " ".join(
        block.text for block in result.content if isinstance(block, TextContent)
    )


def audio_of(result: CallToolResult) -> AudioBuffer:
    (block,) = [b for b in result.content if isinstance(b, AudioContent)]
    with wave.open(io.BytesIO(base64.b64decode(block.data)), "rb") as handle:
        import numpy as np

        frames = handle.readframes(handle.getnframes())
        samples = np.frombuffer(frames, "<i2").astype(np.float32) / 32767.0
        return AudioBuffer(samples, handle.getframerate())


async def test_the_seven_tools_are_offered(client: TestClient) -> None:
    server = client.app.state.mcp  # type: ignore[attr-defined]
    async with Client(server) as session:
        names = {tool.name for tool in (await session.list_tools()).tools}
    assert names == {
        "synthesize",
        "clone_voice",
        "transcribe",
        "dub_video",
        "job_status",
        "list_voices",
        "check_health",
    }


class TestVoicePerAgent:
    async def test_two_agents_speak_in_their_bound_voices(
        self, client: TestClient
    ) -> None:
        client.put("/v1/agents/claude-code", json={"voice": "Narrator"})
        client.put("/v1/agents/cursor", json={"voice": "Reviewer"})

        first = await call(client, "claude-code", "synthesize", {"text": "Done."})
        second = await call(client, "cursor", "synthesize", {"text": "Done."})

        assert "voice Narrator" in text_of(first)
        assert "voice Reviewer" in text_of(second)
        assert detect(audio_of(first)).detected
        profiles = {take["profile_id"] for take in client.get("/v1/takes").json()}
        assert len(profiles) == 2

    async def test_an_unbound_agent_is_told_how_to_bind(
        self, client: TestClient
    ) -> None:
        result = await call(client, "new-agent", "synthesize", {"text": "Hi."})
        assert result.is_error
        assert "voxforge agents bind new-agent" in text_of(result)
        assert client.get("/v1/takes").json() == []

    async def test_a_named_voice_overrides_the_binding(
        self, client: TestClient
    ) -> None:
        client.put("/v1/agents/claude-code", json={"voice": "Narrator"})
        result = await call(
            client, "claude-code", "synthesize", {"text": "Hi.", "voice": "reviewer"}
        )
        assert "voice Reviewer" in text_of(result)

    async def test_connecting_records_the_agent(self, client: TestClient) -> None:
        await call(client, "zed", "list_voices")
        (agent,) = client.get("/v1/agents").json()
        assert agent["client_name"] == "zed"
        assert agent["last_seen_at"] is not None
        assert agent["profile_id"] is None

    async def test_list_voices_says_who_is_bound(self, client: TestClient) -> None:
        client.put("/v1/agents/claude-code", json={"voice": "Narrator"})
        result = await call(client, "claude-code", "list_voices")
        body = result.structured_content or {}
        narrator = next(v for v in body["voices"] if v["name"] == "Narrator")
        assert narrator["bound_to"] == ["claude-code"]
        assert body["your_voice"] == narrator["id"]

    async def test_unknown_direction_is_refused(self, client: TestClient) -> None:
        result = await call(
            client,
            "a",
            "synthesize",
            {"text": "Hi.", "voice": "Narrator", "instructions": "like a pirate"},
        )
        assert result.is_error
        assert "pirate" in text_of(result)


class TestCloneVoice:
    @pytest.mark.parametrize(
        ("arguments", "says"),
        [
            ({"consent_class": "probably_fine"}, "consent_class must be one of"),
            ({"consent_class": "documented_consent"}, "consent_reference"),
        ],
    )
    async def test_consent_is_checked_first(
        self, client: TestClient, tmp_path: Path, arguments: dict[str, str], says: str
    ) -> None:
        reference = tmp_path / "me.wav"
        reference.write_bytes(b"RIFF")
        result = await call(
            client,
            "a",
            "clone_voice",
            {"reference_path": str(reference), "name": "Me", **arguments},
        )
        assert result.is_error
        assert says in text_of(result)

    async def test_without_a_cloning_engine_says_so(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        reference = tmp_path / "me.wav"
        reference.write_bytes(b"RIFF")
        result = await call(
            client,
            "a",
            "clone_voice",
            {
                "reference_path": str(reference),
                "name": "Me",
                "consent_class": "own_voice",
            },
        )
        assert result.is_error
        assert "no installed engine clones voices" in text_of(result)


class TestTranscribeAndJobs:
    async def test_inline_audio(self, client: TestClient) -> None:
        sink = io.BytesIO()
        with wave.open(sink, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x00" * 1600)
        result = await call(
            client,
            "a",
            "transcribe",
            {"audio_base64": base64.b64encode(sink.getvalue()).decode()},
        )
        assert (result.structured_content or {})["text"] == "Hello there."

    async def test_a_path_and_inline_audio_together_are_refused(
        self, client: TestClient
    ) -> None:
        result = await call(
            client, "a", "transcribe", {"path": "x.wav", "audio_base64": "AAAA"}
        )
        assert result.is_error

    async def test_dub_video_returns_a_job_to_poll(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        video = tmp_path / "talk.mp4"
        video.write_bytes(b"\x00" * 64)
        queued = await call(
            client,
            "a",
            "dub_video",
            {"path": str(video), "target_language": "es", "voices": ["Narrator"]},
        )
        assert not queued.is_error, text_of(queued)
        job_id = (queued.structured_content or {})["job_id"]
        status = await call(client, "a", "job_status", {"job_id": job_id})
        assert (status.structured_content or {})["state"] == "queued"

    async def test_dub_video_with_a_missing_file(self, client: TestClient) -> None:
        result = await call(
            client,
            "a",
            "dub_video",
            {"path": "/nowhere/talk.mp4", "target_language": "es"},
        )
        assert result.is_error

    async def test_an_unknown_job(self, client: TestClient) -> None:
        result = await call(client, "a", "job_status", {"job_id": "nope"})
        assert result.is_error

    async def test_check_health(self, client: TestClient) -> None:
        result = await call(client, "a", "check_health")
        body = result.structured_content or {}
        assert body["speech"] is True
        assert body["worker"] == "not managed here"


class TestAgentsRoutes:
    def test_bind_list_unbind(self, client: TestClient) -> None:
        bound = client.put("/v1/agents/claude-code", json={"voice": "Narrator"})
        assert bound.status_code == 200
        assert bound.json()["profile_name"] == "Narrator"
        assert [a["client_name"] for a in client.get("/v1/agents").json()] == [
            "claude-code"
        ]
        assert client.delete("/v1/agents/claude-code").status_code == 204
        assert client.delete("/v1/agents/claude-code").status_code == 404

    def test_binding_an_unknown_voice_is_404(self, client: TestClient) -> None:
        response = client.put("/v1/agents/a", json={"voice": "Nobody"})
        assert response.status_code == 404
