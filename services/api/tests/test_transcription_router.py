"""Contract tests for transcription, transcripts, and cleanup configuration.

The cleanup-configuration tests carry most of the weight. That endpoint is the
one that can send a user's words off their machine, and ADR-014 puts the
acknowledgement gate on the server precisely so a client that does not render
the warning cannot skip it.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient


class TestTranscribe:
    def test_a_missing_file_is_404(self, client: TestClient) -> None:
        response = client.post(
            "/v1/transcribe", json={"audio_path": "/nonexistent/audio.wav"}
        )
        assert response.status_code == 404

    def test_an_empty_path_is_rejected(self, client: TestClient) -> None:
        assert client.post("/v1/transcribe", json={"audio_path": ""}).status_code == 422

    def test_voice_activity_filtering_defaults_on(self, client: TestClient) -> None:
        # Whisper produces confident sentences over silence; ADR-012 makes
        # filtering the default, and a default that flips silently is a bug.
        from voxforge_api.schemas.transcription import TranscribeRequest

        assert TranscribeRequest(audio_path="x").vad is True


class TestTranscripts:
    def test_lists_nothing_initially(self, client: TestClient) -> None:
        response = client.get("/v1/transcripts")
        assert response.status_code == 200
        assert response.json() == []

    def test_unknown_transcript_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/transcripts/nope").status_code == 404

    def test_exporting_something_absent_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/transcripts/nope/export").status_code == 404


class TestCleanupConfig:
    def test_starts_disabled_and_unconfigured(self, client: TestClient) -> None:
        """ADR-014: off by default, and unconfigured by default."""
        body = client.get("/v1/cleanup/config").json()
        assert body["enabled"] is False
        assert body["base_url"] is None
        assert body["has_api_key"] is False

    def test_the_api_key_is_never_returned(self, client: TestClient) -> None:
        """A settings screen does not need the secret in order to render it.

        An endpoint that hands it back is one more place it can leak -- into a
        proxy log, a browser cache, a screenshot.
        """
        client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "llama3",
                "api_key": "sk-secret-value-here",
            },
        )
        body = client.get("/v1/cleanup/config").json()

        assert body["has_api_key"] is True
        assert "sk-secret-value-here" not in json.dumps(body)

    def test_a_local_endpoint_needs_no_acknowledgement(
        self, client: TestClient
    ) -> None:
        response = client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "llama3",
            },
        )
        assert response.status_code == 200
        assert response.json()["tier"] == "local"

    def test_a_public_endpoint_is_refused_without_acknowledgement(
        self, client: TestClient
    ) -> None:
        """The gate lives on the server, deliberately.

        A client that does not render the warning must not be able to enable
        the thing the warning is about.
        """
        response = client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "https://api.example.com/v1",
                "model": "gpt",
            },
        )
        assert response.status_code == 422
        assert "outside your network" in response.json()["detail"]

    def test_a_public_endpoint_is_accepted_with_acknowledgement(
        self, client: TestClient
    ) -> None:
        response = client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "https://api.example.com/v1",
                "model": "gpt",
                "acknowledged": True,
            },
        )
        assert response.status_code == 200
        assert response.json()["tier"] == "public"

    def test_a_private_endpoint_also_needs_acknowledgement(
        self, client: TestClient
    ) -> None:
        response = client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "http://192.168.1.50:8000/v1",
                "model": "m",
            },
        )
        assert response.status_code == 422
        assert "local network" in response.json()["detail"]

    def test_a_spoofed_local_url_is_treated_as_public(self, client: TestClient) -> None:
        """End to end through the API, not only in the classifier's unit tests.

        This is the request an attacker-supplied configuration would make.
        """
        response = client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "http://127.0.0.1.evil.example/v1",
                "model": "m",
            },
        )
        assert response.status_code == 422

    def test_the_tier_description_is_rendered_server_side(
        self, client: TestClient
    ) -> None:
        # So the wording cannot drift between clients, or be softened by one.
        client.put(
            "/v1/cleanup/config",
            json={
                "enabled": True,
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "m",
            },
        )
        body = client.get("/v1/cleanup/config").json()
        assert "not leave your computer" in body["tier_description"]

    def test_omitting_the_key_leaves_a_stored_one_alone(
        self, client: TestClient
    ) -> None:
        """A settings screen that does not re-send the key must not erase it."""
        base = {
            "enabled": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3",
        }
        client.put("/v1/cleanup/config", json={**base, "api_key": "sk-keep-me-please"})
        client.put("/v1/cleanup/config", json={**base, "model": "llama3.1"})

        assert client.get("/v1/cleanup/config").json()["has_api_key"] is True

    def test_an_empty_key_clears_it(self, client: TestClient) -> None:
        base = {
            "enabled": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "llama3",
        }
        client.put("/v1/cleanup/config", json={**base, "api_key": "sk-remove-me"})
        client.put("/v1/cleanup/config", json={**base, "api_key": ""})

        assert client.get("/v1/cleanup/config").json()["has_api_key"] is False


class TestCleanupPreview:
    def test_previews_the_rules_pass_without_storing(self, client: TestClient) -> None:
        response = client.post("/v1/cleanup/preview", json={"text": "um, hello there"})

        assert response.status_code == 200
        assert response.json()["text"] == "Hello there"
        assert response.json()["changed"] is True

    def test_uses_the_configured_replacements(self, client: TestClient) -> None:
        client.put(
            "/v1/cleanup/config",
            json={"enabled": False, "replacements": {"voxforge": "VoxForge"}},
        )
        body = client.post("/v1/cleanup/preview", json={"text": "hi voxforge"}).json()
        assert "VoxForge" in body["text"]

    def test_empty_text_is_harmless(self, client: TestClient) -> None:
        assert client.post("/v1/cleanup/preview", json={"text": ""}).status_code == 200
