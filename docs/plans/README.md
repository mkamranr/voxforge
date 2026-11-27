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
| [M5](M5.md) | Containerised deployment: one container per engine, desktop connects to compose | ✅ |
| [M6](M6.md) | Dubbing v1: separate, transcribe, translate, synthesize, remix, mux | ✅ |
| [M7](M7.md) | Incremental re-dub and the directorial layer | plan awaiting approval |
| M8 | Long-form: EPUB/PDF import, `.m4b` export | planned |
| M9 | Interop: OpenAI-compatible API, MCP, `.voxproj`, published images | planned |
| M10 | Extensibility: plugin SDK, Tier-1 engines, remote workers | planned |
| M11 | Hardening: eval harness, onboarding, signed installers | planned |

M5 was inserted after M4 when deployment on Docker became a requirement
([ADR-018](../decisions/ADR-018-containerised-runtime.md)); every later
milestone moved down by one. Dubbing, begun as M5 on its own branch, is M6,
and its ADRs moved from 018–020 to 019–021. Plans and ADRs written before that
keep their original numbering.

The section numbers each plan cites refer to [SPEC.md](../../SPEC.md).
