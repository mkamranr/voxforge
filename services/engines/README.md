# `services/engines`

Engine adapters, one package per engine. **Empty until M2.**

Each engine declares a capability manifest (spec §5). The orchestrator reads it
and *rejects* jobs an engine cannot do, naming one that can — it never silently
substitutes.

Per [ADR-004](../../docs/decisions/ADR-004-tier0-cpu-engine-tier.md), **Tier 0 is
the ONNX/GGUF CPU tier**, not a torch-based model. Torch engines are Tier 1,
one-click install, and are gated by the manifest's `devices` and `platforms`
fields.

| Tier | What | Milestone |
|---|---|---|
| 0 | ONNX/GGUF cloning TTS + Whisper-family ASR, CPU, runs anywhere | M2 / M3 |
| 1 | Torch GPU engines, word-timestamp ASR, streaming ASR | M10 |
| 2 | Community plugins via `packages/plugin-sdk` | M10 |

Heavy engines run in their own subprocess with their own dependency set, so a
crashing engine cannot take down the backend (spec §4).

## Deployed: one container per engine (M5)

Each engine is built into its own image by the one parametrised `Dockerfile`
here:

```sh
docker build -f services/engines/Dockerfile --build-arg ENGINE=piper .
```

The image holds the engine's environment, built from its own `uv.lock`, plus
[`gateway/`](gateway/README.md) as the entrypoint. The gateway spawns the
engine once per connection. A manifest's `endpoint` (`engine-<id>:7700`) is
where the backend reaches it when `VOXFORGE_RUNTIME=container`. Its
`interpreter` is used only on a development host. Adding an engine means adding
its manifest to the api image and a service to `compose.yaml`, and
`tests/unit/test_compose.py` fails until both exist.
