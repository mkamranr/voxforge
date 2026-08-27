# VoxForge — build specification: a local-first voice & dubbing studio

> The specification this repository is built against. It is written to be executed incrementally, milestone by milestone, not in one shot.

---

## 0. Role and working agreement

You are the lead engineer on a greenfield desktop application. Work in milestones, not in one giant pass.

**Rules for the whole engagement:**

1. Before writing code for a milestone, write a short plan to `docs/plans/M<n>.md` and stop for my approval.
2. One milestone = one branch = one PR-sized diff. Never mix refactors with features.
3. Every module you create gets a test in the same commit. No exceptions, including "trivial" ones.
4. No file over 400 lines. If a router, component, or service crosses it, split it before adding more.
5. Every dependency you add must be justified in the commit message (what it replaces, license, install size).
6. When you hit an ambiguous product decision, write the options into `docs/decisions/ADR-<n>.md` with a recommendation and ask me — do not silently pick.
7. Keep `README.md`, `CHANGELOG.md`, and `docs/STRUCTURE.md` current at the end of every milestone.
8. Assume the user has no GPU until proven otherwise. CPU must be a first-class, tested path.
9. Never commit model weights, audio fixtures over 1 MB, or anything under `data/`.

---

## 1. Product definition

**VoxForge** is a cross-platform desktop application for local, offline speech work: voice cloning, voice design, video dubbing, system-wide dictation, and long-form narration (audiobooks, stories, podcasts).

**Positioning:** everything a hosted voice API does, but the audio never leaves the machine unless the user explicitly opts in. No account, no API key, no credits, no usage meter for the core workflow.

**North star:** a non-technical user opens the app, drops in a 10-minute video, and exports a professionally dubbed version in another language in under 10 minutes of wall-clock time — without reading documentation and without ever seeing a spinner that outlasts their patience.

**Three quality bars that define "done":**

- **Cloning:** a 10-second reference clip produces speech a casual listener cannot distinguish from the reference speaker in a blind pairwise test.
- **Dubbing:** a human editor reviewing the output changes wording, not timing. Segment boundaries, speech rate, and speaker assignment are already right.
- **Latency:** warm single-sentence synthesis under 5 seconds on an M-series Mac and under 3 seconds on a mid-range CUDA GPU.

---

## 2. Reference product and the gaps you are closing

This design is informed by an existing open-source project (VoiceStudio / OmniVoice-Studio) that established the shape of this category: a Tauri + React shell over a FastAPI backend, 16 pluggable TTS engines, 11 ASR engines, an OpenAI-compatible local API, and an MCP server. That architecture is sound and you should follow its broad strokes.

**What that project does well and you should keep:**

- Registry-based engine plugins so TTS/ASR backends are swappable at runtime.
- A loopback-only backend with explicit, opt-in gates for LAN/remote access.
- An OpenAI-compatible `/v1/audio/*` surface so existing SDKs work by changing one base URL.
- An MCP server so coding agents can synthesize and transcribe locally.
- Analytics off by default, content-free when enabled.
- Honest engine capability tables — refusing a job an engine cannot do rather than silently substituting.

**The gaps you are explicitly fixing.** Each of these is a real weakness in the reference product's own published roadmap or docs. Treat them as first-class requirements, not stretch goals:

| # | Gap in the reference product | What VoxForge must do instead |
|---|---|---|
| G1 | Re-dubbing a 2-hour video after changing one word re-renders everything | **Incremental re-dub.** Content-address every segment (text + voice + engine + params hash). Changing one segment regenerates that segment and its two crossfade neighbours only. Target: <5 s for a one-word edit in a 2-hour project. |
| G2 | No natural-language direction over delivery | **Directorial layer.** Per-segment free-text notes ("make this urgent", "slower, sadder") that compile into translation tone, TTS `instruct` text, and a speech-rate target. Directorial edits must trigger incremental re-dub, not a full rebuild. |
| G3 | Job metadata survives restart, but the actual work does not | **Step-level resumability.** Checkpoint after every pipeline stage (download, demux, separate, transcribe, diarize, translate, synthesize, mux). `kill -9` mid-dub then relaunch resumes from the last completed stage. |
| G4 | No first-run onboarding or sample asset | **Guided first run.** A bundled, license-clean 30-second sample clip and a 4-step interactive tour that produces a real output artifact. Ship the sample as a CC0 or self-recorded asset — verify the license and record it in `NOTICE`. |
| G5 | Quality is asserted, not measured | **Eval harness.** `scripts/eval.py` runs a fixture set through the full pipeline and reports WER (ASR), speaker-similarity cosine (cloning), CPS/line-length compliance (subtitles), and RTF (speed). Results land in `docs/benchmarks.md` and gate releases. |
| G6 | No per-stage observability | **Metrics from day one.** OpenTelemetry spans per pipeline stage, a Prometheus `/metrics` endpoint, structured JSON logs behind an env flag, and an in-app timeline view showing where a job actually spent its time. |
| G7 | Intel Mac and older Linux are simply unsupported | **Graceful degradation.** ONNX/GGUF CPU-only engine tier that runs anywhere, including x86 macOS and glibc 2.31+. If the fast path is unavailable, fall back and say so plainly in the UI. |
| G8 | Consent and provenance are optional add-ons | **Consent-first by design.** See §6 — this is a hard requirement, not a setting. |
| G9 | Accessibility unaddressed | **WCAG 2.2 AA.** Full keyboard operation, visible focus, screen-reader labels on every control, `prefers-reduced-motion` honoured, no colour-only state. Audited with axe in CI. |
| G10 | Engine plugins are in-tree only | **Out-of-tree plugin SDK.** A published Python package + manifest schema so third parties ship engines without forking. Signed manifests, capability declaration, sandboxed subprocess execution. |

---

## 3. New capabilities beyond the reference product

Build these. They are what makes VoxForge worth existing rather than being a fork.

**Audio & generation**

- **Streaming synthesis.** Token-by-token audio over WebSocket with first-chunk latency under 400 ms, so the UI plays while it generates.
- **Take management.** Every generation is a *take*. Non-destructive history per segment, A/B compare with instant switching, star a take, and a waveform diff between takes.
- **Prosody editor.** Drag a pitch/energy curve over the waveform; the curve conditions the engine where supported and post-processes (PSOLA/WORLD) where not.
- **Pronunciation lexicon.** Project-scoped and global IPA/phoneme overrides with per-engine mapping, plus an "I heard it wrong" one-click correction from the player.
- **Emotion & style presets.** Named, savable delivery presets that compose with directorial notes.
- **Multi-speaker script format.** A plain-text/Markdown script dialect (`@narrator:`, `@alice(whisper):`) that round-trips to and from the timeline.

**Dubbing pipeline**

- **Speech-rate adaptation.** Translate with a length constraint, then time-stretch within a tolerance band before falling back to segment re-timing. Never let a dubbed line run past its shot.
- **Lip-sync-aware timing (tier 1).** Viseme-boundary snapping and phrase-level alignment. Full generative lip-sync is out of scope; snapping is not.
- **Background preservation.** Separate stems, dub the voice stem only, remix with the original bed at the original level. Expose a wet/dry control.
- **Translation memory.** Segment-level TM keyed by source hash, so re-dubbing a series reuses approved translations.
- **Three-column review UI.** Source / literal translation / adapted translation side by side with the critique from the reflection pass, per segment, editable inline.
- **Subtitle compliance.** Netflix-style rules enforced (≤42 chars per line, ≤17 CPS, ≤2 lines, minimum duration) with a lint panel showing violations.

**Platform & integration**

- **Headless server mode.** `voxforge serve` runs the backend with no desktop shell for GPU boxes and CI, with a documented Docker image for CUDA / ROCm / CPU.
- **CLI.** `voxforge dub`, `voxforge say`, `voxforge transcribe`, `voxforge batch` — scriptable, JSON output mode, exit codes that mean something.
- **Watch folders.** Drop a file in a folder, get a rendered output in a sibling folder, driven by a per-folder recipe file.
- **Project format.** A single `.voxproj` zip (manifest JSON + assets + takes) that is portable, diffable, and version-migrated forward.
- **Distributed workers.** Enrol a second machine as a compute worker over an authenticated channel; route by engine capability and current queue depth.
- **MCP server** with `synthesize`, `clone_voice`, `transcribe`, `dub_video`, `list_voices`, `check_health` — plus per-agent voice binding so different agents speak in different voices.
- **Plugin marketplace UI** backed by the out-of-tree SDK from G10.

---

## 4. Technical architecture

Follow this shape unless you have a documented reason not to.

```
Tauri v2 desktop shell (Rust)
   │  IPC · tray · global shortcut · auto-update · sidecar bootstrap
React 19 + Vite + TypeScript UI
   │  HTTP · SSE · WebSocket → 127.0.0.1:<port>
FastAPI backend (Python 3.11–3.12)
   ├── engine registries        TTS · ASR · LLM · separation · diarization
   ├── pipeline orchestrator    resumable, content-addressed, checkpointed
   ├── job store                SQLite + Alembic, SSE replay by sequence
   ├── compatibility APIs       OpenAI-compatible /v1/audio/*, MCP at /mcp
   └── worker transport         authenticated remote compute
Storage: ~/.voxforge/  (projects, voices, models, logs, db)
```

**Stack decisions:**

- **Shell:** Tauri v2 (Rust). Small binaries, real system integration, no bundled Chromium.
- **Frontend:** React 19 + TypeScript strict from commit one. **Do not start in JS and migrate** — that was a costly detour in the reference product. Zustand with feature-sliced stores; no monolithic `App.tsx`. Vitest + Testing Library + Playwright.
- **Design system:** build ~15 primitives (Button, Panel, Field, Input, Select, Dialog, Slider, Badge, Tabs, Segmented, Tooltip, Progress, Menu, Table, Waveform) **in Milestone 1**, before feature UI. Tokens in CSS custom properties. Zero inline styles in feature components — enforce with a lint rule.
- **Backend:** FastAPI + Pydantic v2, `uv` for env management, Alembic for migrations from the first schema.
- **Python packaging:** ship a managed, app-owned virtualenv created on first launch. Never touch the system Python.
- **Engine isolation:** each heavy engine runs in a subprocess with its own dependency set, talking over a small JSON-RPC-ish protocol. A crashing engine must not take down the backend.
- **Model storage:** shared, content-addressed model cache with reference counting, disk-usage reporting, and safe eviction.

**Directory layout:**

```
apps/desktop/          Tauri shell (Rust)
apps/web/              React UI
services/api/          FastAPI app: routers, schemas, middleware
services/core/         pipeline, job store, model manager, config
services/engines/      engine adapters, one package per engine
services/worker/       remote worker client + server
packages/plugin-sdk/   published Python SDK for out-of-tree engines
cli/                   voxforge CLI
scripts/               dev, eval, package, release
docs/                  install, engines, api, adr, plans, benchmarks
tests/                 unit, integration, e2e, fixtures
```

---

## 5. Engine strategy

Do **not** implement 16 engines. Implement the registry properly and ship three tiers.

- **Tier 0 — always available (bundle or first-run download):** one high-quality multilingual cloning TTS (Apache-2.0 or MIT weights) and one Whisper-family ASR. This tier must run on CPU.
- **Tier 1 — one-click install:** two additional TTS engines with different trade-offs (one fast/tiny CPU-only, one high-fidelity GPU), plus a word-timestamp ASR for dubbing and a streaming ASR for dictation.
- **Tier 2 — community plugins:** everything else, via the plugin SDK.

**Every engine declares a capability manifest:**

```yaml
id: example-tts
kind: tts
languages: [en, de, ja]        # or "model-dependent"
supports:
  cloning: true
  instruct: true               # natural-language delivery direction
  streaming: false
  word_timestamps: false
devices: [cuda, mps, cpu]
platforms: [linux-x86_64, darwin-arm64, windows-x86_64]
memory:
  vram_gb_min: 4
  ram_gb_min: 8
license: Apache-2.0
gated: false
```

The orchestrator reads the manifest and **rejects** jobs an engine cannot do, with an actionable error naming an engine that can. It never silently substitutes.

**Licensing discipline:** record every model's license in `NOTICE`. Gated or restrictively licensed weights must show their terms before first download and must never be bundled. Choose the app license deliberately (AGPL-3.0 is the reference product's choice and is defensible for a local-first tool); write the reasoning into `docs/decisions/ADR-001-license.md`.

---

## 6. Safety, consent, and provenance — non-negotiable

Voice cloning is dual-use. Build the guardrails into the data model, not the settings panel.

1. **Consent record on every voice profile.** Creating a profile requires selecting one of: *my own voice*, *documented consent from the speaker* (with a free-text reference field), *synthetic/designed voice*, or *public-domain/licensed asset*. The choice is stored with the profile, shown on every card, and surfaced in exports.
2. **Provenance watermarking on by default.** Embed an inaudible, robust watermark (AudioSeal or equivalent) in all generated audio. Turning it off requires an explicit, logged confirmation and is disabled entirely in headless/API mode unless a flag is set.
3. **Detection tool shipped in-app.** Users can drop any file in and check whether VoxForge generated it.
4. **C2PA-style sidecar manifest** on export: engine, model version, timestamp, watermark status, consent class.
5. **No bypass affordances.** Do not build features whose primary use is evading detection or impersonating a specific real person. Reject such feature requests in review and note why.
6. **Clear docs** on lawful use, with a plain-language section on impersonation and jurisdictional variation — and no legal advice.

---

## 7. Security model

- Backend binds to loopback only by default; no key, PIN, or header needed for local tools.
- Two independent, inert-by-default gates for non-loopback access: a per-session **share PIN** (6 digits, regenerated each time sharing is enabled, never persisted) for consumption routes, and a durable **API key** env var for everything including WebSockets.
- **Separate consumption from administration.** Routes that touch host paths, settings, or model installation are RCE-class. They are reachable from loopback or with the API key only — never with a brute-forceable PIN.
- First-party UI exchanges the master key once for a short-lived session; it never stores the master.
- The MCP transport is unauthenticated by design — document loudly that it belongs behind loopback, Tailscale, or TLS, and keep a DNS-rebinding host allowlist.
- Path traversal guards on every user-supplied filename. Fuzz them in tests.
- Subprocess arguments are never shell-interpolated.
- Auto-update packages are signed; verify signatures before applying.

---

## 8. Milestones

Do these in order. Each ends with a demo I can run and a green CI.

**M0 — Skeleton (1 week).** Monorepo, CI (lint, typecheck, unit tests, build on all three OSes), Tauri shell launching a React page, FastAPI health endpoint, managed Python env bootstrap, `docs/STRUCTURE.md`.

**M1 — Design system + shell (1 week).** The 15 primitives with a Storybook-style gallery route, tokens, dark/light, reduced-motion, axe passing. Navigation shell, empty states.

**M2 — Synthesize (2 weeks).** Tier-0 TTS engine, model manager with download progress, voice profile CRUD with **consent record**, watermarking, take history, streaming playback. Ship `voxforge say`.

**M3 — Transcribe + dictate (2 weeks).** Tier-0 ASR, global-shortcut dictation widget with live partials, optional local-LLM cleanup, `voxforge transcribe`.

**M4 — Job engine (2 weeks).** Persisted queue, SSE with `after_seq` replay, **step-level checkpointing and resume**, cancellation that actually kills subprocesses, OpenTelemetry spans, `/metrics`, in-app job timeline.

**M5 — Dubbing v1 (3 weeks).** Ingest → separate → transcribe → diarize → translate (translate/reflect/adapt chain) → subtitle-segment (Netflix rules) → synthesize → speech-rate adapt → remix → mux. Three-column review UI. SRT/VTT export including dual-language.

**M6 — Incremental re-dub + directorial layer (2 weeks).** Content-addressed segments, dependency graph, partial regeneration with crossfade repair, per-segment direction notes compiling to translation tone + `instruct` + rate target. **This is the headline feature — benchmark it and put the number in the README.**

**M7 — Long-form (2 weeks).** EPUB/PDF/Markdown import, chapter tree, multi-voice script format, `.m4b` export with chapter markers, batch queue.

**M8 — Interop (1.5 weeks).** OpenAI-compatible `/v1/audio/{speech,transcriptions,voices}`, MCP server with per-agent voice binding, headless mode, Docker images, `.voxproj` format.

**M9 — Extensibility (2 weeks).** Plugin SDK package, manifest schema + signing, Tier-1 engine installs, plugin browser UI, remote workers.

**M10 — Hardening (2 weeks).** Eval harness with published numbers, onboarding tour + sample clip, accessibility audit, install/uninstall scripts with dry-run, diagnostic bundle with scrubbing, self-check command, docs pass, signed installers for macOS/Windows/Linux.

---

## 9. Non-functional requirements

| Area | Requirement |
|---|---|
| **Cold start** | App interactive in under 3 s; first-run model download shows accurate ETA and is resumable |
| **Warm synthesis** | ≤5 s for one sentence on Apple Silicon; ≤3 s on mid-range CUDA |
| **Streaming** | First audio chunk ≤400 ms |
| **Incremental re-dub** | One-word edit in a 2-hour project ≤5 s |
| **Memory** | Runs in 8 GB RAM with Tier-0 engines; idle model unload after a configurable timeout |
| **Disk** | Model cache reports usage per engine; safe eviction; uninstall removes everything and says what it removed |
| **Offline** | After models are installed, every core workflow works with the network cable pulled — verify this in an integration test |
| **i18n** | UI strings externalised from M1; ship English + at least two more locales; RTL-safe layout |
| **Crash safety** | `kill -9` at any pipeline stage loses at most one stage of work |
| **Privacy** | Telemetry off until explicit consent; when on, an allowlisted, content-free schema documented in `docs/telemetry.md` |

---

## 10. Testing strategy

- **Unit:** every service module. Pure functions (subtitle segmentation, timing math, hashing, path safety) get exhaustive coverage including adversarial inputs.
- **Contract:** one smoke test per router asserting status codes and response shape. These run in under 5 seconds and gate every commit.
- **Integration:** full pipeline on a 30-second fixture clip with a tiny engine, run in CI on CPU. Includes a resume-after-kill test and an offline test.
- **E2E:** Playwright covering first run, clone, dub, and dictation happy paths.
- **Eval:** the M10 harness — WER, speaker similarity, subtitle compliance, RTF. Regressions beyond a threshold fail the release job.
- **Accessibility:** axe in CI on every route.
- **Policy:** every bug fix ships with the regression test that would have caught it. State this in `CONTRIBUTING.md` and enforce it in review.

---

## 11. Documentation deliverables

`README.md` (at-a-glance table, install matrix, honest engine capability table, comparison against hosted services, FAQ) · per-platform install guides · troubleshooting · engine guides with disk and memory numbers · `benchmarks.md` with real measured numbers on named hardware · `api-auth.md` · `mcp.md` · `performance.md` · `plugin-sdk.md` · `telemetry.md` · `ROADMAP.md` with per-item status · `CONTRIBUTING.md` · `NOTICE` for model licenses · `uninstall.md`.

**Documentation rules:** state limits plainly. If an engine only really supports five languages well, say five — do not inherit an upstream catalogue number. Every performance claim names the hardware it was measured on. Every "supported" claim has a test behind it.

---

## 12. Start here

Begin with **M0**. Write `docs/plans/M0.md` covering the monorepo layout, the exact toolchain versions, the CI matrix, and the first three ADRs you intend to write (license choice, Tauri vs Electron, Python env strategy). Stop and show me the plan before creating any code.
