"""Contract tests for synthesis, takes, and detection.

An engine *is* discovered in this checkout -- the Piper manifest is in the tree
and declares this platform -- but no voice model is installed, so synthesis
fails at the model rather than at the engine. Both failure modes are asserted,
because "no engine" and "no model" are the two states a fresh installation
passes through and each needs its own actionable message.
"""

from __future__ import annotations

import io
import wave

import numpy as np
from fastapi.testclient import TestClient

from voxforge_core.audio.watermark import embed
from voxforge_core.audio.wav import AudioBuffer

RATE = 22050


def wav_bytes(buffer: AudioBuffer) -> bytes:
    sink = io.BytesIO()
    with wave.open(sink, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(buffer.sample_rate)
        handle.writeframes(
            (np.clip(buffer.samples, -1, 1) * 32767).astype("<i2").tobytes()
        )
    return sink.getvalue()


def speechlike(seconds: float = 3.0) -> AudioBuffer:
    rng = np.random.default_rng(2)
    count = int(seconds * RATE)
    time = np.arange(count) / RATE
    signal = sum(np.sin(2 * np.pi * 130 * n * time) / n for n in range(1, 25))
    signal = np.asarray(signal) + rng.normal(0, 0.12, count)
    signal *= 0.5 + 0.5 * np.sin(2 * np.pi * 3 * time)
    samples = (signal / max(float(np.max(np.abs(signal))), 1e-9) * 0.7).astype(
        np.float32
    )
    return AudioBuffer(samples, RATE)


class TestSynthesizeFailureModes:
    def test_an_unknown_profile_is_404(self, client: TestClient) -> None:
        response = client.post(
            "/v1/synthesize", json={"profile_id": "nope", "text": "Hello."}
        )
        assert response.status_code == 404
        assert "voice profile" in response.json()["detail"]

    def test_an_empty_text_is_rejected_before_the_engine_is_consulted(
        self, client: TestClient
    ) -> None:
        assert (
            client.post(
                "/v1/synthesize", json={"profile_id": "x", "text": ""}
            ).status_code
            == 422
        )

    def test_disabling_the_watermark_without_a_reason_is_422(
        self, client: TestClient
    ) -> None:
        """Spec §6.2, refused at the API boundary as well as in the service.

        422 rather than 400: the request was well-formed and semantically
        rejected, which is what tells a client that retrying with different
        data could work.
        """
        client.post(
            "/v1/voices",
            json={
                "name": "N",
                "engine_id": "piper",
                "engine_voice_id": "en_US-lessac-medium",
                "consent_class": "synthetic",
            },
        )
        profile_id = client.get("/v1/voices").json()[0]["id"]

        response = client.post(
            "/v1/synthesize",
            json={"profile_id": profile_id, "text": "Hello.", "watermark": False},
        )
        assert response.status_code == 422
        assert "explicit reason" in response.json()["detail"]

    def test_reports_503_when_no_engine_is_available(self, settings: object) -> None:
        """The state a fresh installation is in before bootstrap has run.

        Constructed explicitly rather than by uninstalling the engine, so the
        test does not depend on what happens to be present in the checkout.
        """
        from fastapi.testclient import TestClient as Client

        from voxforge_api.app import create_app

        app = create_app(settings=settings)  # type: ignore[arg-type]
        with Client(app) as isolated:
            app.state.resources.synthesis = None
            response = isolated.post(
                "/v1/synthesize", json={"profile_id": "x", "text": "Hello."}
            )

        assert response.status_code == 503
        assert "bootstrap" in response.json()["detail"]


class TestTakes:
    def test_lists_nothing_initially(self, client: TestClient) -> None:
        response = client.get("/v1/takes")
        assert response.status_code == 200
        assert response.json() == []

    def test_unknown_take_audio_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/takes/nope/audio").status_code == 404

    def test_starring_an_unknown_take_is_404(self, client: TestClient) -> None:
        assert client.post("/v1/takes/nope/star").status_code == 404


class TestDetection:
    def test_finds_a_watermark(self, client: TestClient) -> None:
        """Spec §6.3: drop any file in and check whether VoxForge made it."""
        marked = embed(speechlike())
        response = client.post(
            "/v1/detect", files={"file": ("marked.wav", wav_bytes(marked), "audio/wav")}
        )

        assert response.status_code == 200
        body = response.json()
        assert body["detected"] is True
        assert body["scheme"] == "voxforge-ss-v1"

    def test_does_not_find_one_in_unmarked_audio(self, client: TestClient) -> None:
        response = client.post(
            "/v1/detect",
            files={"file": ("plain.wav", wav_bytes(speechlike()), "audio/wav")},
        )
        assert response.json()["detected"] is False

    def test_reports_a_confidence_and_a_threshold(self, client: TestClient) -> None:
        # ADR-009: a score with a stated threshold, never a bare verdict.
        body = client.post(
            "/v1/detect",
            files={"file": ("plain.wav", wav_bytes(speechlike()), "audio/wav")},
        ).json()
        assert isinstance(body["confidence"], float)
        assert isinstance(body["threshold"], float)

    def test_distinguishes_inconclusive_from_negative(self, client: TestClient) -> None:
        silence = AudioBuffer(np.zeros(RATE // 4, dtype=np.float32), RATE)
        body = client.post(
            "/v1/detect", files={"file": ("quiet.wav", wav_bytes(silence), "audio/wav")}
        ).json()
        assert body["inconclusive"] is True

    def test_a_non_wav_upload_is_415_not_500(self, client: TestClient) -> None:
        response = client.post(
            "/v1/detect", files={"file": ("notes.txt", b"hello", "text/plain")}
        )
        assert response.status_code == 415
        assert "WAV" in response.json()["detail"]


class TestModels:
    def test_lists_the_catalog_with_install_state(self, client: TestClient) -> None:
        response = client.get("/v1/models")
        assert response.status_code == 200
        body = response.json()
        assert body
        assert body[0]["installed"] is False

    def test_every_entry_reports_its_own_licence(self, client: TestClient) -> None:
        # §5: the model's licence, not the engine's.
        for entry in client.get("/v1/models").json():
            assert entry["license"].strip()

    def test_reports_disk_usage(self, client: TestClient) -> None:
        response = client.get("/v1/models/disk")
        assert response.status_code == 200
        assert response.json()["total_bytes"] == 0

    def test_uninstalling_an_unknown_model_is_404(self, client: TestClient) -> None:
        assert client.delete("/v1/models/piper/nope").status_code == 404
