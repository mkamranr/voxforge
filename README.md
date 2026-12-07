<div align="center">

<img src="docs/assets/logo.svg" alt="VoxForge logo" width="120" height="120" />

# VoxForge

**A local-first voice and dubbing studio.**

Text to speech, transcription, dictation and full video dubbing, running
entirely on your own machine. No account, no API key, no credits, and your
audio never leaves the computer unless you send it somewhere.

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue?style=flat-square)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/react-19-61DAFB?style=flat-square&logo=react&logoColor=black)](https://react.dev/)
[![Tauri 2](https://img.shields.io/badge/tauri-2-24C8DB?style=flat-square&logo=tauri&logoColor=white)](https://tauri.app/)
[![Docker Compose](https://img.shields.io/badge/docker-compose-2496ED?style=flat-square&logo=docker&logoColor=white)](docs/install-docker.md)
[![CPU only](https://img.shields.io/badge/GPU-not%20required-success?style=flat-square)](docs/benchmarks.md)
[![Offline](https://img.shields.io/badge/runs-offline-success?style=flat-square)](#privacy-and-safety)
<br />
[![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey?style=flat-square)](docs/install-docker.md)
[![Languages](https://img.shields.io/badge/UI-English%20%7C%20Deutsch%20%7C%20%D8%A7%D9%84%D8%B9%D8%B1%D8%A8%D9%8A%D8%A9-informational?style=flat-square)](#features)
[![Accessibility](https://img.shields.io/badge/a11y-axe%20audited-success?style=flat-square)](CONTRIBUTING.md)
[![Watermarked](https://img.shields.io/badge/output-watermarked-orange?style=flat-square)](#privacy-and-safety)

[Features](#features) ·
[Performance](#performance) ·
[Quick start](#quick-start) ·
[Privacy](#privacy-and-safety) ·
[Documentation](#documentation)

</div>

---

## Features

| | |
|---|---|
| **Video dubbing** | Transcribe, translate, re-voice and re-mux a video, with subtitles and a provenance record |
| **Speaker detection** | Finds who speaks when, so each person in a conversation gets their own voice |
| **Instant re-dubbing** | Change one word in a two-hour dub and hear it again in about a second |
| **Audiobooks** | Import an EPUB, PDF or Markdown book, give each character a voice, and export a chaptered `.m4b`; edit a paragraph and only that paragraph is spoken again |
| **Direction notes** | Plain-language notes like *"a bit slower, urgent"* change how a line is delivered |
| **Text to speech** | Fast, CPU-only synthesis with streaming playback |
| **Transcription** | Offline speech recognition, with SRT and VTT export |
| **Dictation** | A global shortcut opens an overlay that transcribes as you speak |
| **Subtitles** | Netflix line-length and reading-rate rules, single or dual language |
| **Background preservation** | Optionally keep the original music and effects under the new voice |
| **Consent and watermarking** | Every voice carries a consent record; generated audio is watermarked |

The interface is available in English, German and Arabic (right to left), in
light and dark themes, and is audited for accessibility on every screen.

## Performance

All figures are CPU-only, with no GPU.

| | Result | Machine |
|---|---|---|
| Re-dub a one-word edit in a two-hour video | **1.29 s** median, 1.98 s p95 | Desktop, Intel i7-6700K |
| Speaker detection | **6.0%** error rate on held-out recordings, about 25 s per 10 minutes of audio | Desktop, Intel i7-6700K |
| Text to speech | 3.4× faster than real time | 2016 laptop, Intel i7-6820HQ |
| Transcription | 3–12× faster than real time, by model size | 2016 laptop, Intel i7-6820HQ |

Every figure names the machine it came from. Methods and raw results are in
[docs/benchmarks.md](docs/benchmarks.md).

## Requirements

- **Docker**: Docker Desktop 4.30+ on macOS or Windows, or Docker Engine 24+
  with Compose v2 on Linux. See the [installation guide](docs/install-docker.md).
- **Disk**: a few GB for the images, plus about 300 MB of models.

To build the desktop app from source you also need Node 22, Rust 1.77+ and
[uv](https://docs.astral.sh/uv/).

## Quick start

Start the backend and its engines, then the desktop app:

```sh
docker compose up -d
pnpm install
pnpm tauri dev
```

The `scripts/voxforge` command runs the CLI inside the stack. Files you pass to
it go in the `./media` folder, the only host folder the containers can read.

**Speak some text:**

```sh
scripts/voxforge models install piper en_US-lessac-medium
scripts/voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"
scripts/voxforge say "Hello from VoxForge." --voice Narrator
```

**Transcribe a recording:**

```sh
scripts/voxforge models install whisper base
scripts/voxforge transcribe media/interview.wav --format srt
```

**Dub a video into German:**

```sh
scripts/voxforge models install whisper base
scripts/voxforge models install opusmt en-de
scripts/voxforge models install piper de_DE-thorsten-medium
scripts/voxforge models install diarize pyannote-seg3-campplus
scripts/voxforge voices add Thorsten --model de_DE-thorsten-medium --consent licensed   --consent-reference "Thorsten-Voice dataset"

scripts/voxforge dub media/interview.mp4 --to de --voice Thorsten --wait
```

Speakers are detected automatically. Pass `--speakers 2` if you know the count,
or `--speakers 1` to skip detection. Repeat `--voice` to give each speaker found
a different voice, in the order they first speak. Review, listen to and merge speakers in the app, or from the
terminal:

```sh
scripts/voxforge dubs speakers <dub-id>
scripts/voxforge dubs merge-speaker <dub-id> speaker-3 --into speaker-1
```

**Narrate a book:**

```sh
scripts/voxforge narrate media/novel.epub --cast narrator=Narrator --wait
```

The book becomes a script you can read and edit: `# Title` starts a chapter,
and `@ann: Hello?` gives a paragraph to a character. Give each character a
voice, then render again. Paragraphs that did not change are not spoken again:

```sh
scripts/voxforge books show <book-id>
scripts/voxforge books cast <book-id> ann=Ann
scripts/voxforge books render <book-id> --wait
scripts/voxforge batch media/shelf/*.epub --cast narrator=Narrator
```

**Follow long-running work:**

```sh
scripts/voxforge jobs list
scripts/voxforge jobs show <job-id>
```

Press **Ctrl+Shift+D** (**Cmd+Shift+D** on macOS) anywhere to dictate.

## Privacy and safety

- **Offline by design.** The backend listens on `127.0.0.1` only, and the
  engines run on an internal network with no route to the internet.
- **Nothing is transmitted.** There is no telemetry exporter in the codebase,
  and a build check fails if one is added.
- **Consent is required.** Every voice profile records whose voice it is and on
  what basis: your own voice, documented consent, synthetic, or licensed.
- **Generated audio is watermarked** by default. Turning it off requires a
  reason, which is recorded with the output.
- **Every export carries a provenance file** naming the engine, the model, the
  consent basis and the watermark.
- **Speaker detection never clones anyone.** It finds who speaks when; using a
  person's voice still requires a voice profile with consent.

## Current limitations

- **No voice cloning yet.** The CPU voices are high quality but fixed; cloning
  needs a GPU engine that is not yet integrated.
- **Translation covers English to German and English to French.**
- **Speaker detection is tuned on English speech.** Accuracy in other
  languages has not been measured, and overlapping speech is spoken by one voice.
- **Background preservation is slow** on CPU, slower than real time, so it is
  off by default.
- **Dictation copies to the clipboard** rather than typing into other
  applications.
- **Scanned PDFs and DRM-protected EPUBs are refused.** There is no OCR, and
  a PDF's two-column layouts and footnotes may need tidying in the script.
- **The watermark is not forensic-grade.** It indicates likely VoxForge output
  with a confidence score; its absence proves nothing.

## Development

```sh
uv sync
bash scripts/ci-local.sh    # lint, type checks and every test suite
```

Individual suites: `uv run pytest`, `pnpm --recursive test`,
`cargo test --workspace`. Browser end-to-end tests and the container tests are
opt-in locally with `VOXFORGE_E2E=1` and `VOXFORGE_DOCKER_TESTS=1`.

If the app cannot reach the backend, its status panel explains why. Otherwise
check `docker compose ps` and `curl http://127.0.0.1:8756/healthz`, and see
[troubleshooting](docs/install-docker.md#troubleshooting).

## Documentation

| | |
|---|---|
| [Installation](docs/install-docker.md) | Running the stack, where your files go, removing everything |
| [Architecture](docs/STRUCTURE.md) | How the code is organised and how processes are isolated |
| [Design decisions](docs/decisions/README.md) | Why things are the way they are, and what was rejected |
| [Benchmarks](docs/benchmarks.md) | Measured performance, and the hardware behind every number |
| [Changelog](CHANGELOG.md) | What changed in each release |
| [Contributing](CONTRIBUTING.md) | How to work on VoxForge |

## License

[AGPL-3.0-or-later](LICENSE). The plugin SDK in `packages/plugin-sdk/` is
Apache-2.0 so third-party engines are not forced open. Model weights carry
their own licences, listed in [NOTICE](NOTICE).
