# VoxForge

A local-first voice and dubbing studio: voice cloning, voice design, video
dubbing, system-wide dictation, and long-form narration. Everything a hosted
voice API does, except the audio never leaves your machine unless you explicitly
send it somewhere. No account, no API key, no credits.

> **Status: M7 — an edit is heard in about a second.** Change one word
> of a two-hour dub and the line is re-spoken and playable in **1.29 s
> (median), 1.98 s (p95)** on a 2015 quad-core CPU
> ([benchmarks](docs/benchmarks.md#re-dub--m7)). A video goes in, and a
> dubbed video, its subtitles and a provenance manifest come out, offline, on
> Docker ([ADR-018](docs/decisions/ADR-018-containerised-runtime.md)).
> **Speakers are not detected, it cannot clone a voice, and dictation is not
> system-wide**. All three are explained below. See the [roadmap](#roadmap).

## What works today

| | |
|---|---|
| Docker deployment | ✅ api + one container per engine, loopback-only publish, no engine egress |
| Tauri v2 desktop shell | ✅ starts the compose stack, says why when it cannot |
| FastAPI backend | ✅ `GET /healthz`, loopback only |
| Design system | ✅ 15 primitives, two-layer tokens, dark and light |
| Text to speech | ✅ Piper, CPU-only, real-time factor 0.297 |
| Streaming playback | ✅ first chunk in ~0.06 s |
| Voice profiles + consent | ✅ consent is required, in four layers |
| Watermark + detector | ✅ on by default, detector in app and CLI |
| Speech to text | ✅ Whisper, CPU-only, 3–12× realtime |
| Live dictation | ✅ global shortcut, overlay, clipboard |
| Transcript cleanup | ✅ rules pass, optional local LLM endpoint |
| Subtitle export | ✅ SRT/VTT/dual-language, Netflix line and reading-rate rules |
| Video dubbing | ✅ transcribe → translate → speak → fit → mux, checkpointed per line |
| Incremental re-dub | ✅ one-word edit in a 2-hour dub playable in 1.29 s median |
| Direction notes | ✅ "a bit slower, urgent" → pacing; tone through an optional LLM |
| Translation | ✅ offline Opus-MT, en→de and en→fr; optional LLM review pass |
| Background preservation | ⚠️ opt-in Demucs separation, **slower than realtime** |
| **Multi-speaker dubs** | ⚠️ a voice per speaker, **labelled by hand until M8** — see below |
| Durable job queue | ✅ survives `kill -9`, resumes at the sentence it reached |
| Job timeline | ✅ live progress per stage, in the app and the terminal |
| Metrics and traces | ✅ in-process behind a flag, **nothing is ever sent** |
| `voxforge` CLI | ✅ `say`, `transcribe`, `dub`, `dubs`, `detect`, `voices`, `models`, `jobs` |
| **Voice cloning** | ❌ **not until M11** — see below |
| **System-wide dictation** | ❌ clipboard, not keystroke injection — see below |
| Languages | ✅ English, Arabic (RTL), German |
| Accessibility | ✅ axe clean on every route × 2 themes × 2 directions |
| CI on three OSes | ⚠️ defined, never executed — no git remote yet |
| WebKit audit | ⚠️ CI only — Playwright installs no browser on macOS 12 |

## Requirements

| | |
|---|---|
| **To run** | |
| Docker | Docker Desktop 4.30+ (macOS, Windows) or Engine 24+ with Compose v2 (Linux) — [install guide](docs/install-docker.md) |
| Disk | several GB of images (unmeasured), plus ~300 MB of models. ≥ 60 GB before M11. |
| **To develop** | |
| OS | macOS 10.15+, Windows 10+, Linux with glibc 2.31+ |
| Node | 22.12–22.x (see `.nvmrc`) |
| Rust | 1.77.2+ (1.97.1 pinned in `rust-toolchain.toml`) |
| [uv](https://docs.astral.sh/uv/) | for the test suite only; the app itself runs in containers |

## Quick start

```sh
docker compose up -d         # backend + engines; the first run builds images
pnpm install
pnpm tauri dev               # window + Vite; starts the stack itself if it is down
```

Then, from the command line. `scripts/voxforge` runs the CLI inside the api
container, where the data is. Files you pass it must be in `./media`, the one
host folder the containers can read ([details](docs/install-docker.md#your-files)):

```sh
scripts/voxforge models install piper en_US-lessac-medium
scripts/voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"
scripts/voxforge say "Hello from VoxForge." --voice Narrator

scripts/voxforge models install whisper base
cp ~/Recordings/hello.wav media/
scripts/voxforge transcribe media/hello.wav
scripts/voxforge transcribe media/hello.wav --format srt
```

Long work runs as a job. Inspect the queue without needing the backend up —
the CLI reads the database directly, because the moment you want it is usually
the moment something is wrong:

```sh
scripts/voxforge jobs list         # what is queued, running, or finished
scripts/voxforge jobs show <id>    # every stage, and how far each one got
scripts/voxforge jobs events <id>  # the full timeline, replayed
```

Press **Cmd/Ctrl+Shift+D** anywhere to dictate into an overlay.

Backend only:

```sh
docker compose up -d
curl http://127.0.0.1:8756/healthz
docker compose logs -f api
```

UI in a real browser, with real devtools:

```sh
bash scripts/dev.sh          # compose stack + Vite, no desktop shell
```

## Checks

```sh
bash scripts/ci-local.sh     # everything CI runs — the gate for a milestone
```

Individually: `uv run pytest`, `pnpm --recursive test`, `cargo test --workspace`.
The Python suite runs on the host (`uv sync` first) and needs no Docker. It
drives engines as local subprocesses *and* through the same gateway the
containers use, so both transports are held to one contract.

Building and running the actual stack is opt-in, like the browser tests:

```sh
VOXFORGE_DOCKER_TESTS=1 bash scripts/ci-local.sh   # Linux, with Docker
```

End-to-end and the accessibility audit are opt-in locally, because they build
the app and drive a real browser:

```sh
VOXFORGE_E2E=1 bash scripts/ci-local.sh    # include them in the gate
pnpm --filter @voxforge/web exec playwright test
```

CI runs them unconditionally.

## Design commitments

These are architectural, not aspirational — each has a test or a gate behind it.

- **Loopback only.** On a host the backend binds `127.0.0.1` and no variable
  can widen it. In Docker the boundary is the port publish, which names
  `127.0.0.1` and is held there by `tests/unit/test_compose.py`. The two gates
  for non-loopback access arrive in M10.
- **Engines have no network.** They sit on an internal Docker network with no
  route out, so spec §9's offline guarantee is structural for them.
- **No orphaned processes.** An engine lives exactly as long as the connection
  that started it: the gateway kills it when the backend goes away, however it
  goes away. Inside the api container the worker still exits on pipe EOF
  rather than by hoping a destructor runs.
- **Argv, never shell strings.** Subprocess arguments are vectors; a path
  containing `; rm -rf $HOME` is inert and tested to survive verbatim.
- **Path traversal is guarded centrally.** `voxforge_core.paths.safe_join`,
  fuzzed with Hypothesis.
- **CPU is the first-class path.** Tier 0 is ONNX and runs without a GPU
  ([ADR-004](docs/decisions/ADR-004-tier0-cpu-engine-tier.md)). Measured at 3.4×
  faster than realtime on a 2016 Intel laptop.
- **Engines run in their own container and their own environment.** A crashing
  engine is a reported error, not a dead backend, and one engine's dependency
  pins are not the whole application's
  ([ADR-011](docs/decisions/ADR-011-engine-process-isolation.md),
  [ADR-018](docs/decisions/ADR-018-containerised-runtime.md)).
- **Engine dependencies cannot collide.** Two engines currently run with
  incompatible pins of both `onnxruntime` and NumPy's major version, and
  neither reaches the backend.
- **Transcript text leaves the machine only if you configure it to.** Audio
  never does. The optional cleanup endpoint classifies the address it dials —
  this machine, your network, or outside — and asks accordingly
  ([ADR-014](docs/decisions/ADR-014-cleanup-endpoint.md)).
- **Colour contrast is a test, not a review item.** Every semantic token pair is
  checked against WCAG 2.2 AA in both themes — including pairs no route renders
  yet, which axe by construction cannot see.
- **RTL is structural.** Component styles use logical properties only, enforced
  by a build check, so Arabic is a data change rather than a stylesheet fork.
- **Accessibility is audited, not asserted.** axe runs against the production
  bundle on every route in both themes and both directions, with overlays
  opened.
- **Long work is resumable.** Jobs checkpoint after every stage *and* after
  every item within one. An integration test SIGKILLs a real worker mid-render
  and asserts the two runs between them perform the work exactly once.
- **Nothing is transmitted.** Metrics and traces exist, in-process, behind a
  flag. There is no OTLP exporter anywhere in the tree and a CI check fails the
  build if one appears — a guarantee that is cheaper to keep than a disabled
  transport would be.

## What it cannot do yet, stated plainly

**There is no voice cloning.** Every permissively licensed CPU engine is
fixed-speaker — they synthesize a voice that ships with the model, and take no
reference clip. Cloning arrives with the Tier-1 GPU engine in M11. A "voice
profile" today means a chosen voice, saved settings, and a consent record. The
reasoning is in the
[ADR-004 amendment](docs/decisions/ADR-004-tier0-cpu-engine-tier.md).

**Piper sounds like Piper.** It is a VITS-class model and audibly synthetic next
to a modern GPU model. Good enough to build a pipeline against; not good enough
for the specification's "professionally dubbed" bar. No claim is made about that
bar until the M12 eval harness produces a number.

**Dictation is not system-wide.** A global shortcut opens an overlay, and the
text goes to your clipboard — one keystroke short of appearing where your cursor
is. Typing into another application means injecting synthetic keystrokes into
it, which needs Accessibility permission and is, mechanically, a keylogger with
the direction reversed. That is not what this feature is for, but it is close
enough to the line that shipping it should be argued on its own merits rather
than arriving as a convenience.
[ADR-013](docs/decisions/ADR-013-dictation-scope.md) has the reasoning.

**Speakers are not detected.** Diarization is M8
([ADR-020](docs/decisions/ADR-020-separation-and-diarization.md)). Every line
of a new dub starts as one speaker; relabel the lines and give each speaker a
voice, and only those lines are re-dubbed. Until then a two-person interview
needs a human to say who speaks when.

**Dubs keep the music only if you ask, and wait.** Without separation the new
voice replaces the whole original track, music and effects included. With it,
Demucs keeps them, at 1.39× the video's length on the slowest supported
machine. That is more than the whole ten-minute budget for a ten-minute video,
which is why it is off by default.

**English into German or French, for now.** Those are the pairs with both a
translation model and a voice in the catalog.

**Transcription subtitles are valid, not compliant.** The dubbing pipeline
enforces the Netflix rules. Plain `voxforge transcribe --format srt` does not,
and its help and the app say so.

**The watermark is not forensic-grade.** It answers "did VoxForge probably
generate this?" honestly. It does not answer "can this be proven against a
motivated adversary?" [ADR-009](docs/decisions/ADR-009-watermarking-scheme.md)
states exactly what it survives and what it does not, and the detector reports a
confidence rather than a verdict. A missing watermark proves nothing.

## Consent and provenance

Voice cloning is dual-use, and the guardrails are in the data model rather than
in a settings panel. Every voice profile carries a consent record — own voice,
documented consent, synthetic, or licensed — and the two that make a claim about
an external document require a reference to it. That is enforced in the form,
the API, the service, and a database constraint.

Generated audio is watermarked by default. Disabling it requires an explicit
reason, which is stored with the take and appears in its manifest; there is no
path that produces unaccounted-for unmarked audio. Every export carries a
provenance sidecar naming the engine, the model hash, the consent class, and the
watermark scheme.

Performance and quality claims name the hardware they were measured on, or they
do not appear. The development machine has no CUDA and no MPS, so the GPU
latency targets in the specification remain **unmeasured and unpublished**
rather than estimated.

## Roadmap

| | | |
|---|---|---|
| **M0** | Skeleton | done |
| **M1** | Design system + shell | done |
| **M2** | Synthesize: Tier-0 TTS, voice profiles, consent, watermarking | done |
| **M3** | Transcribe + dictate | done |
| **M4** | Job engine: queue, checkpointing, resume, metrics | done |
| **M5** | Containerised deployment: one container per engine | done |
| **M6** | Dubbing v1: translate, speak, fit, mux; opt-in separation | done |
| **M7** | Incremental re-dub + directorial layer | done |
| M8 | Diarization: who speaks each line, a voice per speaker | |
| M9 | Long-form: EPUB/PDF import, `.m4b` export | |
| M10 | Interop: OpenAI-compatible API, MCP, `.voxproj`, published images | |
| M11 | Extensibility: plugin SDK, Tier-1 engines, remote workers | |
| M12 | Hardening: eval harness, onboarding, a11y audit, signed installers | |

M5 was inserted when Docker deployment became a requirement, and M8 when
diarization was split from M7 ([ADR-020](docs/decisions/ADR-020-separation-and-diarization.md));
each time, every later milestone moved down by one. Plans and ADRs written before then keep the
numbering they were written with.

## Troubleshooting

**`xcrun: error: active developer path ... does not exist`** (macOS)
Xcode was removed but `xcode-select` still points at it. Permanent fix:

```sh
sudo xcode-select --switch /Library/Developer/CommandLineTools
```

`scripts/ci-local.sh` works around it automatically by setting `DEVELOPER_DIR`.

**`uv: command not found`**
`brew install uv`, or `python3 -m pip install --user uv`. If it is installed but
not found, its bin directory is not on `PATH`.

**`playwright install` refuses every browser** (macOS 12)
Playwright dropped macOS 12 support. The suite falls back to the system Google
Chrome via the `chrome` channel, which is configured automatically. The WebKit
pass runs only in CI.

**Backend not reachable in the UI**
The status panel says why when the desktop app knows: Docker missing, Docker
stopped, still building images, or the compose error itself. Otherwise check
`docker compose ps` and `curl http://127.0.0.1:8756/healthz`. More in the
[Docker guide](docs/install-docker.md#troubleshooting).

## Documentation

| | |
|---|---|
| [SPEC.md](SPEC.md) | What is being built, and why. The document every plan cites. |
| [docs/install-docker.md](docs/install-docker.md) | Running the stack: requirements, your files, what is exposed, removing everything. |
| [docs/STRUCTURE.md](docs/STRUCTURE.md) | Directory map, the three workspaces, process lifetime, engine isolation. |
| [docs/decisions/](docs/decisions/README.md) | 18 ADRs, indexed. Every non-obvious choice, with the option that was rejected and the cost accepted. |
| [docs/plans/](docs/plans/README.md) | One plan per milestone, written before the code and committed alongside it. |
| [docs/benchmarks.md](docs/benchmarks.md) | Measured numbers, the machine they came from, and an explicit list of what is *not* measured. |
| [CHANGELOG.md](CHANGELOG.md) | Per milestone: added, fixed, proven, learned. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | The working agreement, including the regression-test policy. |

Start with the ADRs if you want to know why something is the way it is; they
carry the reasoning that the code can only imply.

## License

[AGPL-3.0-or-later](LICENSE), except `packages/plugin-sdk/` which is Apache-2.0
so out-of-tree engines are not forced open. Reasoning in
[ADR-001](docs/decisions/ADR-001-license.md). Model weights carry their own
licenses, tracked in [NOTICE](NOTICE).
