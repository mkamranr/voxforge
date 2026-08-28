# Milestone plans

One plan per milestone, written **before** any code for it and committed as the
first change on that milestone's branch. Each names the decisions it will have
to make, the risks it can already see, and the verification it will be held to.

Reading a plan next to the milestone's changelog entry is the honest measure of
how well the work was understood in advance: the plans are not edited after the
fact to match what happened.

| | Milestone | Delivered |
|---|---|---|
| [M0](M0.md) | Skeleton: monorepo, CI, Tauri shell, health endpoint | ✅ |
| [M1](M1.md) | Design system, navigation shell, i18n, accessibility audit | ✅ |
| [M2](M2.md) | Synthesize: Tier-0 TTS, voice profiles, consent, watermarking | ✅ |
| [M3](M3.md) | Transcribe and dictate, transcript cleanup | ✅ |
| [M4](M4.md) | Job engine: queue, checkpoints, resume, cancellation, telemetry | ✅ |
| [M5](M5.md) | Dubbing v1: separate, transcribe, translate, synthesize, remix, mux | planned |
| M6 | Incremental re-dub and the directorial layer | planned |
| M7 | Long-form: EPUB/PDF import, `.m4b` export | planned |
| M8 | Interop: OpenAI-compatible API, MCP, headless, Docker | planned |
| M9 | Extensibility: plugin SDK, Tier-1 engines, remote workers | planned |
| M10 | Hardening: eval harness, onboarding, signed installers | planned |

The section numbers each plan cites refer to [SPEC.md](../../SPEC.md).
