# Architecture decision records

One file per decision that was not obvious. Each states the options that were
considered, which was chosen, and — the part that matters six months later —
**the cost that was accepted**. A decision recorded without its cost is a
decision nobody can revisit honestly.

Several of these were amended after measurement contradicted them. The
amendments are in place rather than rewritten, so the original reasoning and
what disproved it both survive.

| | Decision | Milestone | Note |
|---|---|---|---|
| [001](ADR-001-license.md) | AGPL-3.0-or-later, Apache-2.0 for the plugin SDK | M0 | |
| [002](ADR-002-tauri-vs-electron.md) | Tauri v2 over Electron | M0 | Cost: WebView variance across platforms |
| [003](ADR-003-python-env-strategy.md) | uv-provisioned CPython, app-owned venv | M0 | **Amended:** 3.12 → 3.11, no ONNX wheel for macOS x86_64. **Amended (M5):** runtime moves into containers |
| [004](ADR-004-tier0-cpu-engine-tier.md) | Tier 0 is ONNX/GGUF on CPU | M0 | **Amended:** Tier 0 does not clone at all |
| [005](ADR-005-gallery-route-not-storybook.md) | A gallery route, not Storybook | M1 | |
| [006](ADR-006-css-modules-and-tokens.md) | CSS Modules and custom properties | M1 | |
| [007](ADR-007-i18n-react-i18next.md) | react-i18next | M1 | Arabic's six CLDR plural categories decided it |
| [008](ADR-008-tier0-tts-engine.md) | Piper as the Tier-0 TTS engine | M2 | Licence checked against PyPI, not recalled |
| [009](ADR-009-watermarking-scheme.md) | In-house spread-spectrum watermark | M2 | With an explicit threat model and what it does *not* survive |
| [010](ADR-010-persistence.md) | SQLAlchemy 2.0 and Alembic over SQLite | M2 | |
| [011](ADR-011-engine-process-isolation.md) | Each engine is a separate process and environment | M2 | **Amended (M5):** the process boundary becomes a container |
| [012](ADR-012-tier0-asr-engine.md) | faster-whisper as the Tier-0 ASR engine | M3 | |
| [013](ADR-013-dictation-scope.md) | Dictation is overlay-and-clipboard, not keystroke injection | M3 | The line, and why it is not crossed casually |
| [014](ADR-014-cleanup-endpoint.md) | Transcript cleanup: local rules, optional endpoint | M3 | Address classification, fail-closed |
| [015](ADR-015-worker-process.md) | Jobs run in a separate worker process | M4 | Cost: the process tree becomes three deep |
| [016](ADR-016-job-store.md) | Job store, event log, content-addressed checkpoints | M4 | Per-item checkpointing goes past what the spec asks |
| [017](ADR-017-observability.md) | Observability with no exporter | M4 | An absent transport, not a disabled one |
| [018](ADR-018-containerised-runtime.md) | Docker containers: one per engine, desktop connects to compose | M5 | Amends 003 and 011. Cost: Docker Desktop as a prerequisite, no MPS. **Amended (M10):** published to GHCR, amd64 and arm64, signed |
| [019](ADR-019-machine-translation-engine.md) | Translation is an engine kind; the LLM chain sits on top | M6 | **Amended:** NLLB is CC-BY-NC; Opus-MT, and its licence varies per pair |
| [020](ADR-020-separation-and-diarization.md) | Demucs for separation, diarization deferred | M6 | **Amended:** separation is opt-in — measured RTF 1.39, the north star does not fit it; diarization moved to M8, and shipped there (ADR-025) |
| [021](ADR-021-ffmpeg-acquisition.md) | ffmpeg fetched into the model cache, LGPL build | M6 | **Amended:** baked into the api image, hash-verified, since Docker is the runtime |
| [022](ADR-022-time-stretch.md) | Lines fitted with ffmpeg `atempo`, watermarked after | M6 | Accepted |
| [023](ADR-023-incremental-redub.md) | Incremental re-dub: a stored graph per line, the voice track patched in place | M7 | Accepted. Five seconds means edit to playable; the export follows in the background |
| [024](ADR-024-direction-notes.md) | Direction notes are compiled once, offline by rules or by the ADR-014 endpoint | M7 | Accepted. `instruct` is stored until M11 |
| [025](ADR-025-diarization.md) | Diarization on sherpa-onnx: pyannote segmentation, CAM++ embedding, threshold 0.7 | M8 | Accepted. Accuracy outside English is unmeasured |
| [026](ADR-026-long-form.md) | Long-form: a book is its script, the `@name(note):` dialect, `.m4b` at -18 LUFS, batches | M9 | Accepted. No OCR; EPUB imports best |
| [027](ADR-027-openai-compatible-api.md) | OpenAI-compatible `/v1/audio/*`: a stated subset, voices never substituted, refusals over silent ignoring | M10 | Accepted |
| [028](ADR-028-mcp.md) | MCP over Streamable HTTP and stdio, a voice per agent by client name, a Host allowlist | M10 | Accepted. Needs the API key when exposed |
| [029](ADR-029-access-gates.md) | Access gates: route classes, the API key and the share PIN, exposure chosen by configuration | M10 | Accepted. Exposed mode asks local tools for the key too |
| [030](ADR-030-voxproj.md) | `.voxproj`: a deterministic zip, lean exports, forward migration, consent that travels unchanged | M10 | Accepted |

## Writing one

An ADR is worth the file when a reasonable engineer would ask "why is it like
this?" and the code cannot answer. It should name what was rejected and what
that rejection costs — an ADR that only argues for the chosen option is a
justification, not a decision record.

When measurement later contradicts one, amend it in place. The wrong original
reasoning is the useful part: it shows what looked true beforehand.
