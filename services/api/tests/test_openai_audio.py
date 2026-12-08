"""The OpenAI-compatible routes, through the official SDK (ADR-027).

The client is ``openai.OpenAI`` with only ``base_url`` changed, as a user's
code would have it. The engines are replaced: speech is a tone whose length
follows ``length_scale``, and transcription returns a fixed result, so what is
tested is the translation layer, not Piper or Whisper. The compressed formats
need ffmpeg and skip without it; the container test runs them for real.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import wave
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import openai
import pytest
from fastapi.testclient import TestClient

from voxforge_core import Settings
from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionResult
from voxforge_core.audio import detect
from voxforge_core.audio.wav import AudioBuffer, read_wav
from voxforge_core.media.tools import FfmpegUnavailable, locate_tools
from voxforge_core.synthesis import SynthesisService

RATE = 22050


def _has_ffmpeg() -> bool:
    """Whether a working ffmpeg is found, run rather than merely located.

    Some Python distributions put a shim named ffmpeg on PATH that rejects
    ffmpeg's own options; that is a host without ffmpeg, not a failure.
    """
    try:
        configured = os.environ.get("VOXFORGE_FFMPEG_DIR")
        tools = locate_tools(Path(configured) if configured else None)
    except FfmpegUnavailable:
        return False
    probe = subprocess.run(  # noqa: S603 - argv vector, no shell
        [str(tools.ffmpeg), "-hide_banner", "-version"],
        capture_output=True,
        check=False,
    )
    return probe.returncode == 0


needs_ffmpeg = pytest.mark.skipif(
    not _has_ffmpeg(), reason="no working ffmpeg (set VOXFORGE_FFMPEG_DIR)"
)


class ToneSynthesis(SynthesisService):
    """Synthesis with the engine replaced by a tone, recording its settings."""

    rendered: list[dict[str, object]]

    def _render(
        self, model_path: Path, text: str, settings: dict[str, object]
    ) -> AudioBuffer:
        self.rendered.append(dict(settings))
        scale = settings.get("length_scale", 1.0)
        seconds = 1.5 * (float(scale) if isinstance(scale, (int, float)) else 1.0)
        time = np.arange(int(seconds * RATE)) / RATE
        harmonics = sum(np.sin(2 * np.pi * 140 * n * time) / n for n in range(1, 20))
        noise = np.random.default_rng(2).normal(0, 0.12, time.size)
        samples = (np.asarray(harmonics) + noise) * (
            0.5 + 0.5 * np.sin(2 * np.pi * 3 * time)
        )
        peak = float(np.max(np.abs(samples))) or 1.0
        return AudioBuffer((samples / peak * 0.6).astype(np.float32), RATE)


class FixedTranscription:
    """Transcription with the engine replaced by one known answer."""

    def __init__(self) -> None:
        """Start with nothing asked."""
        self.requests: list[TranscriptionRequest] = []

    def close(self) -> None:
        """Nothing to stop."""

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        assert request.audio_path.is_file()
        self.requests.append(request)
        words = [
            {"text": " Hello", "start": 0.0, "end": 0.4, "probability": 0.9},
            {"text": " there.", "start": 0.4, "end": 0.9, "probability": 0.9},
        ]
        return TranscriptionResult(
            transcript_id="t1",
            text=" Hello there.",
            language="en",
            language_probability=0.99,
            duration_seconds=1.0,
            segments=[
                {
                    "index": 0,
                    "text": " Hello there.",
                    "start": 0.0,
                    "end": 0.9,
                    "avg_logprob": -0.2,
                    "no_speech_prob": 0.01,
                    "words": words,
                }
            ],
        )


@pytest.fixture
def app_client(settings: Settings) -> Iterator[TestClient]:
    from voxforge_api.app import create_app

    app = create_app(settings=settings)
    with TestClient(app) as client:
        resources = app.state.resources
        synthesis = ToneSynthesis(
            settings=settings,
            db=resources.db,
            models=SimpleNamespace(  # type: ignore[arg-type]
                require=lambda spec: SimpleNamespace(primary_path=Path("m.onnx"))
            ),
            manifest=None,  # type: ignore[arg-type]
            repo_root=resources.repo_root,
        )
        synthesis.rendered = []
        resources.synthesis = synthesis
        resources.transcription = FixedTranscription()
        response = client.post(
            "/v1/voices",
            json={
                "name": "Narrator",
                "engine_id": "piper",
                "engine_voice_id": "en_US-lessac-medium",
                "consent_class": "synthetic",
            },
        )
        assert response.status_code in (200, 201), response.text
        yield client


@pytest.fixture
def sdk(app_client: TestClient) -> openai.OpenAI:
    """The SDK as user code builds it, with the app as its transport."""
    return openai.OpenAI(
        base_url="http://testserver/v1",
        api_key="unused-on-loopback",
        http_client=app_client,
        max_retries=0,
    )


def _resources(client: TestClient) -> Any:
    """The running app's resources, untyped for the test's own fakes."""
    return client.app.state.resources  # type: ignore[attr-defined]


def _wav(data: bytes) -> AudioBuffer:
    with wave.open(io.BytesIO(data), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate()
    samples = np.frombuffer(frames, "<i2").astype(np.float32) / 32767.0
    return AudioBuffer(samples, rate)


class TestSpeech:
    def test_wav_is_a_watermarked_take(
        self, sdk: openai.OpenAI, app_client: TestClient
    ) -> None:
        response = sdk.audio.speech.create(
            model="tts-1", voice="Narrator", input="Hello there.", response_format="wav"
        )
        assert detect(_wav(response.content)).detected
        takes = app_client.get("/v1/takes").json()
        assert [take["text"] for take in takes] == ["Hello there."]
        assert takes[0]["watermark_scheme"]

    def test_pcm_is_raw_16_bit_samples(self, sdk: openai.OpenAI) -> None:
        response = sdk.audio.speech.create(
            model="gpt-4o-mini-tts",
            voice="narrator",
            input="Hi.",
            response_format="pcm",
        )
        assert len(response.content) == 2 * int(1.5 * RATE)

    @needs_ffmpeg
    @pytest.mark.parametrize(
        ("response_format", "magic"),
        [
            ("mp3", (b"ID3", b"\xff\xf3", b"\xff\xfb")),
            ("opus", (b"OggS",)),
            ("aac", (b"\xff\xf1", b"\xff\xf9")),
            ("flac", (b"fLaC",)),
        ],
    )
    def test_encoded_formats(
        self, sdk: openai.OpenAI, response_format: Any, magic: tuple[bytes, ...]
    ) -> None:
        response = sdk.audio.speech.create(
            model="tts-1-hd",
            voice="Narrator",
            input="Hi.",
            response_format=response_format,
        )
        assert response.content.startswith(magic)

    def test_streamed_wav_arrives_and_is_stored(
        self, sdk: openai.OpenAI, app_client: TestClient
    ) -> None:
        with sdk.audio.speech.with_streaming_response.create(
            model="tts-1",
            voice="Narrator",
            input="One sentence. And another.",
            response_format="wav",
            stream_format="audio",
        ) as response:
            body = b"".join(response.iter_bytes())
        pcm = body[44:]
        assert len(pcm) == 2 * 2 * int(1.5 * RATE)
        (take,) = app_client.get("/v1/takes").json()
        takes_dir = Path(_resources(app_client).settings.takes_dir)
        stored = read_wav(takes_dir / f"{take['id']}.wav")
        assert detect(stored).detected

    @needs_ffmpeg
    def test_streamed_mp3_is_encoded_as_it_goes(
        self, sdk: openai.OpenAI, app_client: TestClient
    ) -> None:
        with sdk.audio.speech.with_streaming_response.create(
            model="tts-1",
            voice="Narrator",
            input="One sentence. And another. And a third.",
            response_format="mp3",
            stream_format="audio",
        ) as response:
            body = b"".join(response.iter_bytes())
        assert body.startswith((b"ID3", b"\xff\xf3", b"\xff\xfb"))
        assert len(app_client.get("/v1/takes").json()) == 1

    def test_speed_and_instructions_set_the_pace(
        self, sdk: openai.OpenAI, app_client: TestClient
    ) -> None:
        sdk.audio.speech.create(
            model="tts-1",
            voice="Narrator",
            input="Hi.",
            response_format="pcm",
            speed=2.0,
            instructions="a bit slower",
        )
        (settings,) = _resources(app_client).synthesis.rendered
        assert settings["length_scale"] == pytest.approx(1.075 / 2.0, abs=1e-3)

    def test_an_unknown_voice_lists_the_voices(self, sdk: openai.OpenAI) -> None:
        with pytest.raises(openai.BadRequestError) as caught:
            sdk.audio.speech.create(model="tts-1", voice="alloy", input="Hi.")
        error = caught.value.body
        assert isinstance(error, dict)
        assert error["param"] == "voice"
        assert "Narrator" in error["message"]

    def test_an_alias_maps_a_builtin_name(
        self, sdk: openai.OpenAI, app_client: TestClient
    ) -> None:
        settings = _resources(app_client).settings
        settings.voice_aliases["alloy"] = "Narrator"
        response = sdk.audio.speech.create(
            model="tts-1", voice="alloy", input="Hi.", response_format="pcm"
        )
        assert response.content

    @pytest.mark.parametrize(
        ("arguments", "param"),
        [
            ({"model": "dall-e-3"}, "model"),
            ({"response_format": "ogg"}, "response_format"),
            ({"stream_format": "sse"}, "stream_format"),
            ({"speed": 9.0}, "speed"),
            ({"instructions": "in a pirate accent"}, "instructions"),
            ({"extra_body": {"seed": 4}}, "seed"),
        ],
    )
    def test_unsupported_is_refused_naming_the_parameter(
        self, sdk: openai.OpenAI, arguments: dict[str, Any], param: str
    ) -> None:
        call: dict[str, Any] = {"model": "tts-1", "voice": "Narrator", "input": "Hi."}
        call.update(arguments)
        with pytest.raises(openai.BadRequestError) as caught:
            sdk.audio.speech.create(**call)
        assert isinstance(caught.value.body, dict)
        assert caught.value.body["param"] == param

    def test_native_routes_keep_their_own_errors(self, app_client: TestClient) -> None:
        assert "detail" in app_client.post("/v1/synthesize", json={}).json()


class TestTranscriptions:
    @pytest.fixture
    def audio(self, tmp_path: Path) -> Path:
        path = tmp_path / "clip.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x00" * 16000)
        return path

    def test_json(self, sdk: openai.OpenAI, audio: Path) -> None:
        result = sdk.audio.transcriptions.create(model="whisper-1", file=audio)
        assert result.text == "Hello there."

    @pytest.mark.parametrize(
        ("response_format", "expected"),
        [("text", "Hello there.\n"), ("srt", "00:00:00,000 --> "), ("vtt", "WEBVTT")],
    )
    def test_text_formats(
        self, sdk: openai.OpenAI, audio: Path, response_format: Any, expected: str
    ) -> None:
        result = sdk.audio.transcriptions.create(
            model="whisper-1", file=audio, response_format=response_format
        )
        assert expected in str(result)

    def test_verbose_json_with_words(
        self, sdk: openai.OpenAI, audio: Path, app_client: TestClient
    ) -> None:
        result = sdk.audio.transcriptions.create(
            model="gpt-4o-transcribe",
            file=audio,
            language="en",
            response_format="verbose_json",
            timestamp_granularities=["word", "segment"],
        )
        assert [word.word for word in result.words or []] == ["Hello", "there."]
        assert result.segments and result.segments[0].end == pytest.approx(0.9)
        (request,) = _resources(app_client).transcription.requests
        assert request.word_timestamps and request.language == "en"

    @pytest.mark.parametrize(
        ("arguments", "param"),
        [
            ({"model": "tts-1"}, "model"),
            ({"response_format": "diarized_json"}, "response_format"),
            ({"prompt": "Names: Zoë"}, "prompt"),
            ({"temperature": 0.7}, "temperature"),
            ({"timestamp_granularities": ["word"]}, "timestamp_granularities[]"),
        ],
    )
    def test_unsupported_is_refused_naming_the_parameter(
        self, sdk: openai.OpenAI, audio: Path, arguments: dict[str, Any], param: str
    ) -> None:
        call: dict[str, Any] = {"model": "whisper-1", "file": audio}
        call.update(arguments)
        with pytest.raises(openai.BadRequestError) as caught:
            sdk.audio.transcriptions.create(**call)
        assert isinstance(caught.value.body, dict)
        assert caught.value.body["param"] == param


def test_voices_lists_the_profiles(app_client: TestClient) -> None:
    body = app_client.get("/v1/audio/voices").json()
    assert body["object"] == "list"
    assert [voice["name"] for voice in body["data"]] == ["Narrator"]
    assert json.dumps(body)
