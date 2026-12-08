# Repository structure

How the monorepo is laid out, what each part is for, and which milestone fills
the parts that are still empty.

## Three workspaces, one tree

| Workspace | Manifest | Members |
|---|---|---|
| pnpm | `pnpm-workspace.yaml` | `apps/*`, `packages/*` |
| uv | `pyproject.toml` → `[tool.uv.workspace]` | `services/api`, `services/core`, `services/worker`, `cli` |
| Cargo | `Cargo.toml` → `[workspace]` | `apps/desktop/src-tauri` |

The Cargo workspace lives at the repository root specifically so there is one
shared `target/` directory rather than one per crate. That matters: a Tauri
debug build is a few gigabytes.

Each engine under `services/engines` is deliberately *not* a workspace member:
it has its own lockfile and environment, so one engine's pinned dependencies
cannot constrain another's (ADR-011). `packages/plugin-sdk` holds only a README
until M11 fills it; adding an empty package to a workspace would make the
lockfile lie about what exists.

## Directory map

```
apps/
  desktop/          Tauri v2 shell (Rust): window, starts the compose stack  M0
                    (spawned the backend directly until M5)                  M5
    src-tauri/resources/compose.yaml  the release copy it bundles           M10
  web/              React 19 + Vite + TypeScript UI                          M0
    src/styles/       token layers: tokens.css (primitive), themes.css        M1
    src/ui/           the 15 primitives, one .tsx + .module.css each          M1
    src/i18n/         i18next setup, locale metadata, provider                M1
    src/locales/      en, ar, de catalogs                                     M1
    src/app/          shell, routing, section table                           M1
    src/routes/dub/   three-column review: segment row, timecode              M6
                      direction, speakers, voice track preview              M7
    src/routes/narrate/ script and chapter tree, cast table, render + player M9
    src/routes/settings/ Sharing (the PIN) and Agents (a voice per agent)    M10
    src/routes/projects/ Open and Export project (.voxproj)                  M10
    e2e/              Playwright: axe, keyboard, layout                       M1
                      Narrate with a book open, axe and keyboard             M9
                      Sharing, Agents, an imported voice, axe and keyboard  M10
services/
  api/              FastAPI: routers, schemas, middleware                    M0
    Dockerfile        the app image: backend + worker + core + CLI           M5
    access/           route classes, the API key, the share PIN (ADR-029)    M10
    openai_compat/    /v1/audio/*: errors, speech, transcripts (ADR-027)     M10
    mcp/              MCP tools, Streamable HTTP mount (ADR-028)             M10
  core/             config, paths, db, models, engines, audio                M0
    asr/              transcription, partials, dictation, subtitles          M3
    cleanup/          rules pass, endpoint client, address classifier        M3
    db/               models.py (M2-M3), jobs.py (M4), dubs.py (M6),        M0
                      books.py (M9)
    dubbing/          subtitle rules, speech-rate fitting, voice timeline   M6
                      line graph, frame-exact layout, in-place patching     M7
                      words to speakers, voice pool, speaker samples        M8
    directing/        direction notes: rules and endpoint compilers         M7
    longform/         books: the script dialect, store, batches, chapter    M9
                      layout; importers/ for EPUB, PDF and Markdown
    jobs/             queue, state machines, checkpoints, event log          M4
      kinds/            synthesis, transcription, and dub job definitions    M4
                        redub and export, review, coalescing (dub/)          M7
                        narrate: plan, render, assemble, export (narrate/)   M9
    media/            container probing, ffmpeg command lines (ADR-021)      M6
                      the .m4b encode: chapters, tags, cover (audiobook.py)  M9
    telemetry/        spans, metrics, JSON logs -- no exporter (ADR-017)     M4
    translation/      the chain, the mt-engine client, the endpoint reviewer M6
    separation/       client for the opt-in separator engine (ADR-020)       M6
    diarization/      client for the diarizer engine (ADR-025)               M8
    runtime.py        engine discovery, shared by backend and worker         M4
    projects/         .voxproj: format, export, import, migrations (ADR-030) M10
    archives.py       the guarded zip reader every import goes through       M10
    agents.py         MCP agents seen, and the voice bound to each           M10
  engines/          one standalone project per engine, each with its own
                    lockfile and virtualenv -- NOT uv workspace members      M2
    piper/            Tier-0 TTS (GPL-3.0, onnxruntime 1.16.3, numpy<2)      M2
    whisper/          Tier-0 ASR (MIT, ctranslate2, onnxruntime 1.19)        M3
    opusmt/           Tier-0 MT (MIT, ctranslate2, sentencepiece)            M6
    demucs/           Tier-0 separation (MIT, torch 2.11 CPU), opt-in        M6
    diarize/          Tier-0 diarization (Apache-2.0, sherpa-onnx), default  M8
    gateway/          stdlib-only: one engine process per connection         M5
    Dockerfile        every engine image, parametrised by ENGINE             M5
  worker/           the job worker: claims, runs, checkpoints, resumes      M4
                    (M11 extends the same process over a network)
packages/
  plugin-sdk/       published Python SDK for out-of-tree engines (Apache-2.0) M11
cli/                the `voxforge` command                                   M2
                    serve, agents, mcp (a stdio proxy), project             M10
scripts/            bootstrap, dev, ci-local, check-file-size, check-css,
                    check-no-exporter                                    M0
  release-compose.py  writes the release copy of compose.yaml               M10
  bench-m*.py       the benchmarks behind docs/benchmarks.md
  voxforge          the CLI, run inside the api container                    M5
compose.yaml        the deployed stack; its boundary is a unit test          M5
                    names the published GHCR images, keeps build:         M10
compose.headless.yaml  exposed: every interface, key or PIN required        M10
.github/workflows/
  ci.yml            every suite, on every platform
  release.yml       multi-arch images on a v* tag; a dry run on a branch    M10
docs/
  plans/            one plan per milestone, written before the code
  decisions/        ADRs
tests/
  unit/             environment invariants; the compose boundary            M5
                    the release compose copy, and the version everywhere   M10
  integration/      resume-after-kill through real processes                 M4
                    a re-dub killed mid-patch, repaired by the next one     M7
                    a narration killed mid-render; a real .m4b by ffprobe    M9
                    the compose stack, opt-in, Linux + Docker                M5
                    the stack exposed: no credential, key, PIN             M10
  e2e/              Playwright                                               M1
  fixtures/         small, license-cleared assets
```

## Toolchain

Pinned by config files, not by convention.

| Tool | Version | Pinned in |
|---|---|---|
| Node | 22.17.1 | `.nvmrc`, `engines` in `package.json` |
| pnpm | 10.34.5 | `packageManager` in `package.json` (via Corepack) |
| TypeScript | 5.x, `strict` | `tsconfig.base.json` |
| React | 19.x | `apps/web/package.json` |
| Vite | 7.x | `apps/web/package.json` |
| Vitest | 4.x | `apps/web/package.json` |
| Playwright | 1.62 | `apps/web/package.json` |
| ESLint | 10.x | `apps/web/package.json` |
| react-router | 7.x | `apps/web/package.json` |
| i18next | 25.x | `apps/web/package.json` |
| Rust | 1.97.1 | `rust-toolchain.toml` |
| Tauri | 2.x | `Cargo.toml`, `package.json` |
| Python | 3.11.x (uv-provisioned) | `.python-version`, `uv.lock` |
| SQLAlchemy | 2.0 | `services/core/pyproject.toml` |
| Alembic | 1.19 | `alembic.ini` |

CI additionally exercises Python **3.12**, the ceiling the spec allows.

3.11 is the default because ONNX Runtime, which ADR-008 makes the Tier-0
inference runtime, ships no macOS `x86_64` wheel for 3.12 that installs on
macOS 12 — so on 3.12 the Tier-0 engine cannot run on the tier gap G7 exists to
support. See the
[ADR-003 amendment](decisions/ADR-003-python-env-strategy.md#amendment-m2--python-311-not-312).

## Design system

Two token layers, and components may reference only the second.

```
tokens.css    raw scales      --neutral-950, --space-4, --dur-fast
     ↓  mapped per theme
themes.css    semantic        --surface-base, --text-muted, --accent
     ↓
*.module.css  components      composed only from semantic tokens
```

Dark is defined on bare `:root`; light is redefined under both
`[data-theme="light"]` and `@media (prefers-color-scheme: light)`. Plain CSS
cannot share a block between an attribute selector and a media query, so the
light values are necessarily written twice — a test asserts the copies stay
identical.

Contrast is enforced as a **unit test over the token table**, not left to axe.
axe only sees pairs a rendered route produces; the token test checks every
declared pair in both themes, including ones no route uses yet.

Borders split by function, not by weight: `--border-subtle` and
`--border-default` are structural dividers and decorative under WCAG 1.4.11,
while `--border-strong` and `--control-border` identify components and are held
to 3:1. Outlining an input with `--border-default` is a bug.

## Internationalisation

English, Arabic, German. Arabic is not decoration: it makes RTL a tested
property rather than a claim, and it has six CLDR plural categories where
English and German have two, so it is the only one of the three that proves the
plural handling is real.

- Strings live in `src/locales/<locale>/common.json` and are typed — a mistyped
  key is a compile error.
- `lang` and `dir` are set on `<html>` before the first render, so portalled
  content inherits them and the page never paints in the wrong direction first.
- Component styles use logical properties only, enforced by
  `scripts/check-css.sh`, so a new locale is a data change and not a stylesheet
  fork.

## Conventions

- **No file over 400 lines** (spec rule 4). Enforced by
  `scripts/check-file-size.sh` in CI, over git-tracked sources only.
- **Logical properties and semantic tokens only** in component CSS. Enforced by
  `scripts/check-css.sh`.
- **Every user-visible string goes through `t()`.** A literal in JSX is a review
  failure, not a cleanup task.
- **Every module ships its test in the same commit** (spec rule 3).
- **Every dependency is justified in its commit message** — what it replaces,
  its license, its install size (spec rule 5).
- **Never commit** model weights, audio fixtures over 1 MB, or anything under
  `data/` (spec rule 9). Weight and media extensions are gitignored, so a
  legitimate fixture must be force-added.
- **TypeScript strict and mypy strict from commit one.** Spec §4 calls out
  starting in JS and migrating as a costly detour in the reference product.
- **No inline styles in feature components** (spec §4), enforced by a
  `no-restricted-syntax` ESLint rule.

## Engine isolation

Each engine is a **standalone project**, not a workspace member: its own
`pyproject.toml`, its own lockfile. Deployed, each gets **its own image**,
built from that lockfile and nothing else (ADR-018). On a development host
each has its own `.venv`, provisioned by `bootstrap.sh`, so the test suite can
run engines as local subprocesses.

This is not architecture for its own sake. As of M3:

| | numpy | onnxruntime | ctranslate2 |
|---|---|---|---|
| backend | 2.4.6 | absent | absent |
| piper | **1.26.4** | **1.16.3** | absent |
| whisper | 2.4.6 | 1.19.2 | 4.8.1 |
| opusmt (M6) | from ctranslate2 | absent | 4.9.1 |

Two engines with incompatible pins of both `onnxruntime` and NumPy's major
version. A shared environment could not express that at all. See
[ADR-011](decisions/ADR-011-engine-process-isolation.md).

## Data leaving the machine

Exactly one path exists, and it is off by default: the optional transcript
cleanup endpoint ([ADR-014](decisions/ADR-014-cleanup-endpoint.md)). Since M6
the same endpoint, under the same acknowledgement, also runs dubbing's reflect
and adapt passes ([ADR-019](decisions/ADR-019-machine-translation-engine.md)).
Dub segments are transcripts, and one setting means one place to turn it off.

- **Transcript text only. Audio never leaves**, under any configuration.
- The address is classified — this machine, this network, or outside — and the
  acknowledgement gate lives on the **server**, so a client that does not
  render the warning cannot skip it.
- Any credential is in the OS keychain, namespaced per data directory, and is
  never logged, never returned by the API, and redacted from errors.
- Cleanup failing returns the raw transcript. It cannot lose one.

## Backend binding

`127.0.0.1` only, and not configurable. `Settings.host` is a property rather
than a field, so no environment variable or flag can reach it. The two gates for
non-loopback access — a per-session share PIN for consumption routes and a
durable API key for everything — are M10, and until they exist there must be no
way to expose the process.

**In Docker the boundary moves, it does not widen** (ADR-018). Inside a
container, loopback is the container's own and unreachable from anywhere, so
the backend binds the container's interfaces (`Settings.bind_host`, derived
from `VOXFORGE_RUNTIME`, still not a setting). The boundary becomes the port
publish in `compose.yaml`, which names `127.0.0.1`. `tests/unit/test_compose.py`
fails if it ever names anything else, if an engine publishes a port, or if an
engine joins a network with a route out.

## The container runtime (M5)

```
host 127.0.0.1:8756 ─publish─▶ [api]  backend ──stdin pipe──▶ worker
                                  │  shared volume voxforge-data:/data
                    internal net  ├──TCP──▶ [engine-piper]   gateway ─▶ engine
                                  ├──TCP──▶ [engine-whisper] gateway ─▶ engine
                                  └──TCP──▶ [engine-opusmt]  gateway ─▶ engine  (M6)
```

- **The worker stays the backend's child**, inside the api container, so the
  M4 process tree and its kill tests carry over unchanged, and SQLite is only
  ever opened by one container.
- **Each engine container runs the gateway**, which spawns the unchanged
  engine module once per connection and bridges the socket to its stdin and
  stdout. The engine's stderr and exit code travel back on the same socket
  behind control-character prefixes no JSON line can start with.
- **The supervisor has two transports** with one contract: `StdioTransport`
  (local `Popen`) and `RemoteProcess` (a gateway connection shaped like a
  `Popen`). The supervisor test suite runs in full against both.
- **Every container mounts the data volume at `/data`**, so a file path in an
  engine message names the same file everywhere. Side-channel audio goes to
  `Settings.scratch_dir` on that volume, never `/tmp`, which only the writing
  container can see.

## Process lifetime

Since M5 the desktop shell owns no Python process. It starts the compose stack
if it is down and leaves it running when the window closes, because the CLI and
a browser may be using it too (`VOXFORGE_STOP_ON_QUIT=1` changes that). Until
M5 it spawned the backend directly and held its stdin as a parent-death pipe;
that mechanism now lives one level down, between the backend and the worker.

Across containers, the equivalent of the pipe is the connection: a gateway
kills its engine when the connection that spawned it closes, however the client
went away — and `init: true` gives every container a PID 1 that forwards stop
signals and reaps children.

### Three deep, as of M4

```
backend ──stdin pipe──▶ worker ──stdin pipe──▶ engine        (host runtime)
backend ──stdin pipe──▶ worker ──connection──▶ gateway ──▶ engine   (containers)
```

Each parent holds the next one's stdin (or connection) open and never writes
to it as a signal. Whatever
kills a process -- including a signal that runs no cleanup code -- closes that
pipe, and everything below collapses. That property is why M0 chose a pipe over
a destructor, and it matters more now that there are two of them.

Shutdown stops the worker first. Leaving it running while the backend goes
would orphan the whole branch beneath it. There is an integration test that
SIGKILLs a parent and asserts nothing survives.
