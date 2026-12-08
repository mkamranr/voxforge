# OpenAI-compatible API

VoxForge answers OpenAI's audio endpoints, so code written for OpenAI's
speech and transcription APIs runs against a local engine by changing the base
URL. This page lists exactly what is supported. The design and its reasons
are in [ADR-027](decisions/ADR-027-openai-compatible-api.md).

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8756/v1", api_key="unused")

with client.audio.speech.with_streaming_response.create(
    model="tts-1", voice="Narrator", input="Hello from VoxForge."
) as response:
    response.stream_to_file("hello.mp3")

with open("interview.wav", "rb") as audio:
    transcript = client.audio.transcriptions.create(model="whisper-1", file=audio)
print(transcript.text)
```

On loopback the `api_key` is ignored, but the SDK insists on one. When the
backend is [exposed](api-auth.md), it must be the API key or the share PIN.

## Routes

| Route | OpenAI equivalent | Access |
|---|---|---|
| `POST /v1/audio/speech` | Create speech | consumption |
| `POST /v1/audio/transcriptions` | Create transcription | consumption |
| `GET /v1/audio/voices` | none; lists the voices `voice` may name | consumption |

Not provided: `/v1/audio/translations`, chat, the Realtime API and the
Assistants API.

## Speech

| Parameter | Supported |
|---|---|
| `model` | `piper`, or the aliases `tts-1`, `tts-1-hd` and `gpt-4o-mini-tts`, all for the installed CPU engine. An alias picks an engine, not a quality level. |
| `input` | Up to 4,096 characters. |
| `voice` | A voice profile's name or id, as a string or as `{"id": ...}`. |
| `response_format` | `mp3` (default), `wav`, `pcm`, `opus`, `aac`, `flac`. `wav` and `pcm` need no encoder; the others use the bundled ffmpeg. `pcm` is 16-bit little-endian mono at the voice's sample rate. |
| `speed` | 0.25 to 4.0. Combined with the voice's own rate. |
| `instructions` | Direction notes, as in a dub: *"a bit slower, urgent"*. A note the compiler does not understand is refused, not ignored. |
| `stream_format` | `audio` streams the response as it is spoken. `sse` is not supported. |

**Voices are never substituted.** OpenAI's built-in names (`alloy`, `nova`,
and the rest) are not mapped to anything by default. An unknown voice is a
`400` listing the voices that exist. To keep client code that names a
built-in voice, map it explicitly:

```sh
VOXFORGE_VOICE_ALIASES='{"alloy": "Narrator", "nova": "Thorsten"}'
```

**Every response is a take.** Speech made through this route is watermarked,
stored as a take with its voice's consent record. A non-streamed response
names the take in its `X-VoxForge-Take-Id` header. There is no parameter to turn the
watermark off. A streamed response is marked once, as a whole, and is stored
when the stream ends.

## Transcription

Multipart form, as OpenAI's SDK sends it.

| Field | Supported |
|---|---|
| `file` | Any audio or video ffmpeg can read, up to 512 MB. |
| `model` | `whisper`, or the aliases `whisper-1`, `gpt-4o-transcribe` and `gpt-4o-mini-transcribe`, all for the installed CPU engine. |
| `language` | ISO-639-1 code. Detected when omitted. |
| `prompt` | Refused if not empty: the CPU engine takes no prompt. |
| `response_format` | `json` (default), `text`, `srt`, `vtt`, `verbose_json`. |
| `temperature` | `0` only. |
| `timestamp_granularities[]` | `segment`, `word`, or both; `verbose_json` only, as with OpenAI. |

## Errors

Every refusal uses OpenAI's error shape, so SDK error handling works
unchanged, and names the parameter at fault:

```json
{
  "error": {
    "message": "there is no voice 'alloy'. Voices: Narrator, Thorsten. OpenAI's built-in voice names are not mapped unless you add them to VOXFORGE_VOICE_ALIASES.",
    "type": "invalid_request_error",
    "param": "voice",
    "code": "voice_not_found"
  }
}
```

An unknown parameter is refused (`400`, `unknown_parameter`), as is an
unsupported value of a known one, rather
than silently ignored, because ignoring it would return audio that is not what
was asked for. A missing engine or encoder is a `503` that says what to
install.

## Testing against it

The contract tests in `services/api/tests/test_openai_audio.py` drive the
real `openai` Python SDK against the app with only `base_url` changed: speech
in every format, streaming, `instructions`, an unknown voice, an unsupported
parameter, and transcription in every `response_format`. When the SDK adds a
parameter, those tests are where support for it is decided.
