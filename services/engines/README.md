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
| 1 | Torch GPU engines, word-timestamp ASR, streaming ASR | M9 |
| 2 | Community plugins via `packages/plugin-sdk` | M9 |

Heavy engines run in their own subprocess with their own dependency set, so a
crashing engine cannot take down the backend (spec §4).
