<div align="center">

<img src="docs/assets/logo.svg" alt="VoxForge logo" width="120" height="120" />

# VoxForge

**A local-first voice and dubbing studio.**

Text to speech, transcription, video dubbing and audiobooks, running entirely
on your own machine, on the CPU. No account, no API key, no credits, and your
audio never leaves the computer unless you send it somewhere.

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue?style=flat-square)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/react-19-61DAFB?style=flat-square&logo=react&logoColor=black)](https://react.dev/)
[![Tauri 2](https://img.shields.io/badge/tauri-2-24C8DB?style=flat-square&logo=tauri&logoColor=white)](https://tauri.app/)
[![Docker Compose](https://img.shields.io/badge/docker-compose-2496ED?style=flat-square&logo=docker&logoColor=white)](docs/install-docker.md)
[![CPU only](https://img.shields.io/badge/GPU-not%20required-success?style=flat-square)](docs/benchmarks.md)
<br />
[![OpenAI compatible](https://img.shields.io/badge/API-OpenAI%20compatible-412991?style=flat-square)](docs/api-openai.md)
[![MCP server](https://img.shields.io/badge/MCP-server-black?style=flat-square)](docs/mcp.md)
[![Languages](https://img.shields.io/badge/UI-English%20%7C%20Deutsch%20%7C%20%D8%A7%D9%84%D8%B9%D8%B1%D8%A8%D9%8A%D8%A9-informational?style=flat-square)](#features)
[![Accessibility](https://img.shields.io/badge/a11y-axe%20audited-success?style=flat-square)](CONTRIBUTING.md)

[Features](#features) ·
[Performance](#performance) ·
[Quick start](#quick-start) ·
[Integrations](#integrations) ·
[Privacy](#privacy-and-safety) ·
[Documentation](#documentation)

</div>

---

## Features

**Studio**

| | |
|---|---|
| **Video dubbing** | Transcribe, translate, re-voice and re-mux a video, with subtitles and a provenance record |
| **Speaker detection** | Finds who speaks when, so each person in a conversation gets their own voice |
| **Instant re-dubbing** | Change one word in a two-hour dub and hear it again in about a second |
| **Audiobooks** | Import an EPUB, PDF or Markdown book, cast a voice per character, and export a chaptered `.m4b`; an edit re-speaks only the paragraph that changed |
| **Direction notes** | Plain-language notes such as *"a bit slower, urgent"* change how a line is delivered |
| **Text to speech** | Fast CPU synthesis with streaming playback |
| **Transcription** | Offline speech recognition, with SRT and VTT export |
| **Dictation** | A global shortcut opens an overlay that transcribes as you speak |
| **Subtitles** | Netflix line-length and reading-rate rules, single or dual language |

**Integration**

| | |
|---|---|
| **OpenAI-compatible API** | Existing code using OpenAI's speech and transcription APIs works by changing the base URL |
| **MCP server** | AI agents can speak, transcribe and dub, each in a voice you bind to it |
| **Portable projects** | A dub or book is one `.voxproj` file that opens on another machine without re-rendering |
| **Sharing** | Reach the studio from another device with an API key, or hand someone a PIN that can use it but not administer it |
| **CLI** | Every feature from the terminal, with JSON output and meaningful exit codes |

**Trust**

| | |
|---|---|
| **Consent records** | Every voice records whose it is and on what basis, and that record travels with it |
| **Watermarking** | Generated audio is watermarked, including audio made through the API |
| **Provenance** | Every export names the engine, model, consent basis and watermark |

The interface is available in English, German and Arabic (right to left), in
light and dark themes, and every screen is audited for accessibility.

## Performance

All figures are CPU-only, with no GPU.

| | Result | Machine |
|---|---|---|
| Re-dub a one-word edit in a two-hour video | **1.29 s** median, 1.98 s p95 | Desktop, Intel i7-6700K |
| First audio from the OpenAI-compatible API, streamed | **245 ms** median, 371 ms p95 | Desktop, Intel i7-6700K |
| Open a two-hour dub on another machine | **45 s** to import, nothing spoken again | Desktop, Intel i7-6700K |
| Speaker detection | **6.0%** error rate on held-out recordings, about 25 s per 10 minutes of audio | Desktop, Intel i7-6700K |
| Text to speech | 3.4× faster than real time | 2016 laptop, Intel i7-6820HQ |
| Transcription | 3–12× faster than real time, by model size | 2016 laptop, Intel i7-6820HQ |

Every figure names the machine it came from. Methods and raw results are in
[docs/benchmarks.md](docs/benchmarks.md).

## Quick start

### Requirements

- **Docker**: Docker Desktop 4.30+ on macOS or Windows, or Docker Engine 24+
  with Compose v2 on Linux. See the [installation guide](docs/install-docker.md).
- **Disk**: a few GB for the images, plus about 300 MB of models.
- **To build the desktop app**: Node 22, Rust 1.77+ and
  [uv](https://docs.astral.sh/uv/).

### Run it

**From a release**, with no checkout: download `compose.yaml` from the
[latest release](https://github.com/mkamranr/voxforge/releases/latest) and
start it. The images, for `linux/amd64` and `linux/arm64`, are pulled on
first start and are signed ([verify them](docs/install-docker.md#without-a-checkout)).

```sh
docker compose -f compose.yaml up -d
curl http://127.0.0.1:8756/healthz
```

**From a checkout**, building everything from source, with the desktop app:

```sh
docker compose up -d
pnpm install
pnpm tauri dev
```

The app starts the stack itself if it is not running, and explains what is
wrong if it cannot.

### From the terminal

`scripts/voxforge` runs the CLI inside the stack. Files you pass to it go in
the `./media` folder, the only host folder the containers can read.

```sh
# Speak some text
scripts/voxforge models install piper en_US-lessac-medium
scripts/voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"
scripts/voxforge say "Hello from VoxForge." --voice Narrator

# Transcribe a recording
scripts/voxforge models install whisper base
scripts/voxforge transcribe media/interview.wav --format srt

# Dub a video into German
scripts/voxforge models install opusmt en-de
scripts/voxforge models install piper de_DE-thorsten-medium
scripts/voxforge models install diarize pyannote-seg3-campplus
scripts/voxforge voices add Thorsten --model de_DE-thorsten-medium \
  --consent licensed --consent-reference "Thorsten-Voice dataset"
scripts/voxforge dub media/interview.mp4 --to de --voice Thorsten --wait

# Narrate a book
scripts/voxforge narrate media/novel.epub --cast narrator=Narrator --wait
```

Speakers in a dub are detected automatically; repeat `--voice` to give each
one a different voice. A book becomes a script you can read and edit, where
`# Title` starts a chapter and `@ann: Hello?` gives a line to a character.
Re-rendering speaks only what changed. The [CLI reference](cli/README.md)
covers every command.

Press **Ctrl+Shift+D** (**Cmd+Shift+D** on macOS) anywhere to dictate.

## Integrations

**OpenAI SDK.** Point any OpenAI client at VoxForge. Voices are your own
profiles; OpenAI's built-in voice names are never substituted silently.
[Details](docs/api-openai.md).

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8756/v1", api_key="unused")
client.audio.speech.create(model="tts-1", voice="Narrator", input="Hello.")
```

**MCP.** Add VoxForge to an MCP client over Streamable HTTP or stdio, and
bind each agent its own voice. [Details](docs/mcp.md).

```json
{ "mcpServers": { "voxforge": { "type": "http", "url": "http://127.0.0.1:8756/mcp" } } }
```

```sh
scripts/voxforge agents bind claude-code Narrator
```

**Projects.** Move a dub or a book to another machine as one file.
`--lean` leaves the rendered audio out, which the other side renders again.

```sh
scripts/voxforge project export dub <dub-id> media/talk.voxproj
scripts/voxforge project import media/talk.voxproj
```

**Another device.** Run the stack exposed with an API key, then share a PIN
from **Settings → Sharing**. [Details](docs/api-auth.md).

```sh
VOXFORGE_API_KEY=$(openssl rand -hex 32) \
  docker compose -f compose.yaml -f compose.headless.yaml up -d
```

## Privacy and safety

- **Offline by design.** The backend listens on `127.0.0.1` only unless you
  expose it, and the engines run on an internal network with no route to the
  internet.
- **Nothing is transmitted.** There is no telemetry exporter in the codebase,
  and a build check fails if one is added.
- **Consent is required.** Every voice profile records whose voice it is and
  on what basis: your own voice, documented consent, synthetic, or licensed.
  A voice imported from a project keeps its record and is marked as imported.
- **Generated audio is watermarked** by default. Turning it off requires a
  reason, which is recorded with the output, and it cannot be turned off
  through the API.
- **Exposed means authenticated.** Shared on a network, every request needs a
  credential, and a share PIN cannot change models, voices or settings, or
  read files on the host.
- **Speaker detection never clones anyone.** It finds who speaks when; using
  a person's voice still requires a voice profile with consent.

## Current limitations

- **No voice cloning yet.** The CPU voices are high quality but fixed;
  cloning needs a GPU engine that is not yet integrated.
- **Translation covers English to German and English to French.**
- **Speaker detection is tuned on English speech.** Accuracy in other
  languages has not been measured, and overlapping speech is spoken by one
  voice.
- **Background preservation is slow** on CPU, slower than real time, so it is
  off by default.
- **Dictation copies to the clipboard** rather than typing into other
  applications.
- **Scanned PDFs and DRM-protected EPUBs are refused.** There is no OCR.
- **The watermark is not forensic-grade.** It indicates likely VoxForge
  output with a confidence score; its absence proves nothing.

## Development

```sh
uv sync
pnpm install
bash scripts/ci-local.sh    # lint, type checks and every test suite
```

Individual suites: `uv run pytest`, `pnpm --recursive test` and
`cargo test --workspace`. Browser end-to-end tests and the container tests
are opt-in locally with `VOXFORGE_E2E=1` and `VOXFORGE_DOCKER_TESTS=1`.

If the app cannot reach the backend, its status panel explains why.
Otherwise check `docker compose ps` and
`curl http://127.0.0.1:8756/healthz`, and see
[troubleshooting](docs/install-docker.md#troubleshooting).

## Documentation

| | |
|---|---|
| [Installation](docs/install-docker.md) | Running the stack, published images, removing everything |
| [CLI](cli/README.md) | Every command, exit codes and JSON output |
| [OpenAI-compatible API](docs/api-openai.md) | The supported subset of OpenAI's audio API |
| [MCP server](docs/mcp.md) | Tools, transports and a voice per agent |
| [Access and sharing](docs/api-auth.md) | The API key, the share PIN and what each reaches |
| [Architecture](docs/STRUCTURE.md) | How the code is organised and how processes are isolated |
| [Design decisions](docs/decisions/README.md) | Why things are the way they are, and what was rejected |
| [Benchmarks](docs/benchmarks.md) | Measured performance, and the hardware behind every number |
| [Changelog](CHANGELOG.md) | What changed in each milestone |
| [Contributing](CONTRIBUTING.md) | How to work on VoxForge |

## License

[AGPL-3.0-or-later](LICENSE). The plugin SDK in `packages/plugin-sdk/` is
Apache-2.0 so third-party engines are not forced open. Model weights carry
their own licences, listed in [NOTICE](NOTICE).
