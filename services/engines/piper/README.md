# `voxforge-engine-piper`

The Tier-0 TTS engine worker. See
[ADR-008](../../../docs/decisions/ADR-008-tier0-tts-engine.md).

## Why this is not a workspace member

It has its own `pyproject.toml`, its own lockfile, and its own `.venv`, and that
is deliberate. On Intel macOS it pins `onnxruntime==1.16.3` and `numpy<2`,
because ONNX Runtime dropped macOS `x86_64` support and 1.16.3 — the newest that
installs on macOS 12 — predates NumPy 2. Imposing those constraints on the whole
backend to satisfy one engine is exactly what
[ADR-011](../../../docs/decisions/ADR-011-engine-process-isolation.md) exists to
avoid.

## Protocol

Newline-delimited JSON on stdin and stdout, one request at a time. Audio is
written to a path the supervisor names; it never travels over the pipe.

| Method | Params | Result |
|---|---|---|
| `ping` | — | `{"pong": true}` |
| `load` | `model_path` | `{"sample_rate"}` |
| `synthesize` | `text`, `output_path`, `length_scale`, `noise_scale`, `noise_w` | `{"sample_rate", "duration_seconds", "frames"}` |
| `unload` | — | `{}` |
| `shutdown` | — | process exits |

Anything written to stderr is captured by the supervisor and attached to the
error the backend reports, so a failure during model load is diagnosable rather
than a timeout.

## Running it by hand

```sh
echo '{"id":1,"method":"ping","params":{}}' \
  | services/engines/piper/.venv/bin/python -m voxforge_engine_piper
```
