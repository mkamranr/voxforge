# ADR-027 — The OpenAI-compatible audio surface

- **Status:** Accepted
- **Date:** 2026-12-08
- **Milestone:** M10
- **Builds on:** [ADR-009](ADR-009-watermarking-scheme.md), [ADR-012](ADR-012-tier0-asr-engine.md), [ADR-024](ADR-024-direction-notes.md), [ADR-029](ADR-029-access-gates.md)

## Context

Spec §2 asks for "an OpenAI-compatible `/v1/audio/*` surface so existing SDKs
work by changing one base URL", and §8 names three routes:
`/v1/audio/{speech,transcriptions,voices}`. A large amount of existing code
calls OpenAI's speech and transcription endpoints through the official SDKs,
and none of it knows VoxForge's own routes (`/v1/synthesize`,
`/v1/transcribe`).

"Compatible" is open-ended. OpenAI's audio API has parameters VoxForge cannot
honour (built-in voices it does not have), and it keeps adding them. The
decision is which subset is promised, and what happens outside it.

## Decision

### The routes

- `POST /v1/audio/speech`: `model`, `input`, `voice`, `response_format`,
  `speed`, `instructions` and `stream_format`.
- `POST /v1/audio/transcriptions`: multipart `file`, `model`, `language`,
  `prompt`, `response_format`, `temperature` and `timestamp_granularities[]`.
- `GET /v1/audio/voices`: the voice profiles, in a list shaped like OpenAI's
  model list (`{"object": "list", "data": [...]}`). OpenAI has no such route;
  the spec names it, and a client needs some way to learn what `voice` may be.

They sit in a router of their own and translate to the existing synthesis and
transcription services. The VoxForge routes are unchanged.

### `model` names an engine

`piper` and `whisper` name the Tier-0 engines. `tts-1`, `tts-1-hd` and
`gpt-4o-mini-tts` are aliases for the installed TTS engine, and `whisper-1`,
`gpt-4o-transcribe` and `gpt-4o-mini-transcribe` for the ASR engine, so client
code written for OpenAI runs unchanged. The aliases select an engine, not a
quality level: `tts-1-hd` is no better than `tts-1`, and the docs say so.

### `voice` names a profile, and nothing is substituted

`voice` is a profile's name (case-insensitive) or id. OpenAI's built-in names
(`alloy`, `echo`, `nova`, …) are **not** mapped to profiles by default. An
unknown voice is a 400 whose message lists the voices that exist. Settings has
an optional alias table, so a user who wants `alloy` to mean a profile can say
so once.

### Unsupported means refused

A parameter in the subset with a value VoxForge cannot honour is refused with
OpenAI's error shape, naming the parameter:

```json
{"error": {"message": "...", "type": "invalid_request_error",
           "param": "response_format", "code": "unsupported_value"}}
```

Parameters outside the subset are refused the same way rather than ignored.
That shape applies to these routes only; VoxForge's own routes keep theirs.

### `instructions` are direction notes

`instructions` is compiled by the ADR-024 compiler, exactly as a note on a dub
line is, so "a bit slower, urgent" means the same thing in both places. A note
the compiler cannot place is refused, as it is in a dub. `speed` (0.25–4.0) is
the rate, multiplied with any rate the note implies.

### Formats

Speech: `wav`, `pcm` (16-bit little-endian, the engine's rate, as OpenAI
does), `mp3`, `opus`, `aac` and `flac`, each one ffmpeg call through the
ADR-021 binary. `stream_format: "audio"` streams the encoded bytes as the
engine produces them; `"sse"` is refused. Transcription: `json`, `text`,
`srt`, `vtt` and `verbose_json`, with segment and word timestamps from the
existing transcript.

### Every generation is a take

Speech from these routes is watermarked, stored as a take, and carries the
profile's consent class in its provenance, the same as speech from the app.
There is no parameter to turn the watermark off: spec §6.2 disables that in
API mode.

## Rejected

- **Mapping OpenAI's voice names to profiles by default.** `alloy` would
  quietly mean whichever profile happened to be first, and a script that
  sounded right on one machine would sound different on the next. Refusing
  with the list costs one edit, once.
- **Accepting and ignoring unknown parameters.** It is the easier way to be
  "compatible", and it means a client asking for something VoxForge does not
  do gets audio that is silently not what it asked for.
- **A separate port or process for the compatible API.** One app, one access
  model (ADR-029); the compatible routes are classed like any other.
- **`/v1/audio/translations`.** Not in the spec's list. Whisper can translate
  to English, but VoxForge's translation runs through Opus-MT (ADR-019), and
  two translation paths would disagree.

## Costs

- The subset has to be kept up with OpenAI's API by hand. The contract tests
  use the official `openai` Python SDK at a pinned version, so a change that
  breaks compatibility fails a test instead of a user.
- Clients that pass a built-in voice name fail until the user adds an alias.
  The error says how.
- One ffmpeg process per compressed response. For a sentence that is tens of
  milliseconds, and the benchmark measures it.
