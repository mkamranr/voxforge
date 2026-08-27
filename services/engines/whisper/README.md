# `voxforge-engine-whisper`

The Tier-0 ASR engine worker. See
[ADR-012](../../../docs/decisions/ADR-012-tier0-asr-engine.md).

## Why this is a separate project

Same reason as the Piper engine, and this one is the test of whether the reason
generalises. It brings **CTranslate2**, a second native inference runtime, into
a tree that already has ONNX Runtime — pinned to 1.16.3 on Intel macOS and
unable to coexist with a modern NumPy. Keeping each engine in its own
environment is what lets both exist at all
([ADR-011](../../../docs/decisions/ADR-011-engine-process-isolation.md)).

## Protocol

Newline-delimited JSON on stdin and stdout, one request at a time — the same
protocol the Piper worker speaks.

| Method | Params | Result |
|---|---|---|
| `ping` | — | `{"pong", "loaded"}` |
| `load` | `model_dir`, `compute_type` | `{"model"}` |
| `transcribe` | `audio_path`, `language`, `word_timestamps`, `beam_size`, `vad` | `{"language", "duration", "segments"}` |
| `unload` | — | `{}` |
| `shutdown` | — | process exits |

## Known model behaviour

Whisper hallucinates on silence and on non-speech audio — a confident,
plausible sentence over a recording of a fan. It is a property of the model
class, not of this integration. Voice-activity filtering is on by default to
reduce it; the documentation says plainly that it cannot be eliminated.
