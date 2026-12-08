# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### M10 — Interop

VoxForge talks to other software. OpenAI's audio SDKs work against it by
changing the base URL, AI agents reach it over MCP in voices bound to them,
a project moves between machines as one file, and the studio can be shared
beyond this computer behind an API key or a PIN
([ADR-027](docs/decisions/ADR-027-openai-compatible-api.md) to
[ADR-030](docs/decisions/ADR-030-voxproj.md)).

#### Added

- **OpenAI-compatible routes**: `POST /v1/audio/speech` (mp3, wav, pcm,
  opus, aac, flac; streamed with `stream_format: "audio"`; `speed`;
  `instructions` as direction notes), `POST /v1/audio/transcriptions` (json,
  text, srt, vtt, verbose_json with segment and word timestamps) and
  `GET /v1/audio/voices`. OpenAI's model names are aliases for the CPU
  engines; its voice names are mapped only through `VOXFORGE_VOICE_ALIASES`.
  Refusals use OpenAI's error shape and name the parameter. Speech through
  these routes is watermarked and stored as a take.
- **MCP server** on Streamable HTTP at `/mcp` and on stdio through
  `voxforge mcp`, with `synthesize`, `transcribe`, `dub_video`, `job_status`,
  `list_voices`, `clone_voice` and `check_health`. A **voice per agent**,
  bound to the client name it connects with, from Settings or
  `voxforge agents bind`; an unbound agent is told how to bind one and is
  never given a default. A `Host` allowlist guards loopback against DNS
  rebinding.
- **Access gates**: every route is classed open, consumption or
  administration. Exposed (`VOXFORGE_EXPOSE=1`, `voxforge serve --expose`,
  `compose.headless.yaml`), every request needs `VOXFORGE_API_KEY`, which
  reaches everything, or a six-digit **share PIN**, made when sharing is
  turned on, held in memory only, and limited to consumption routes. Wrong
  PINs are rate-limited. The backend refuses to start exposed without a key.
- **`.voxproj`**: a dub or book as one deterministic zip, with its script or
  segments, voices with their consent records, source media and rendered
  audio under content addresses. `--lean` leaves the audio out. Two exports
  of one project are byte-identical. Older formats migrate forward; a newer
  one is refused with the version it needs. An imported voice keeps its
  consent record and is marked imported. API, CLI (`voxforge project export|import`)
  and the app.
- **The app**: Settings → Sharing (the PIN, shown once, and what it reaches)
  and Settings → Agents; Open and Export project on Dub and Narrate; an
  imported voice says so on its card. In en, de and ar.
- **Releases**: `release.yml` builds every image natively on amd64 and arm64
  and, on a `v*` tag only, publishes them to GHCR as one multi-arch image
  each, signed with cosign keyless, with build provenance and an SBOM. On a
  branch it is a dry run that pushes nothing. `compose.yaml` names the
  published images; the release copy, with nothing to build, is bundled with
  the desktop app and attached to each release.
- `voxforge serve`, which runs the backend and worker with no desktop.
- `docs/api-openai.md`, `docs/mcp.md` and `docs/api-auth.md`.
- `scripts/bench-m10.py`.

#### Changed

- **The desktop** starts its bundled compose file in a release build, and a
  checkout's in a debug build, and gives the bundled stack a media folder in
  its own data directory.
- **Archives**: every zip VoxForge opens goes through one guarded reader that
  refuses absolute paths, `..`, drive letters, symlinks, duplicates and size
  bombs (property-tested).

#### Proven

- **The real `openai` SDK** against the app, with only `base_url` changed:
  speech in every format, streaming, `instructions`, an unknown voice and an
  unknown parameter, and transcription in every format (contract tests). An
  mp3 it writes, decoded again, is recognised by the watermark detector.
- **Two MCP clients** with different names speak in their bound voices, in
  memory, over Streamable HTTP, and over stdio through the CLI.
- **Every route has an access class**, and the closed/exposed × key/PIN/none
  × consumption/administration matrix holds over HTTP and WebSockets.
- **A dub carried to a fresh data directory re-renders nothing**; a lean one
  speaks every line once, then nothing (integration tests, real jobs). On
  dev-win, the two-hour benchmark project exported in 8.5 s (767.5 MB; lean
  0.3 MB), imported in 45.1 s, and re-dubbed with **0 lines spoken**.
- **The OpenAI layer costs +12 ms** at the median over the native route, and a
  streamed response's first chunk arrives in **245 ms** (p95 371 ms), inside
  spec §9's 400 ms, with the real Piper engine on dev-win.

#### Not yet verified

- **CI and the release dry run** have not run for this milestone: GitHub
  Actions minutes are exhausted on the account. Everything above was run
  locally on dev-win, except the Rust changes (no toolchain on dev-win) and
  the container tests, including the new exposed-stack test (no Docker on
  dev-win).
- **No images are published.** The first release tag waits for a green dry
  run and a decision on making the packages public.

### M9 — Long-form narration

A book becomes an audiobook. It is imported to a plain-text script that can be
read and edited, each character is given a voice, and the render is an `.m4b`
with chapters, tags, cover, watermark and provenance. Every paragraph is
content-addressed, so an edit speaks again only what changed
([ADR-026](docs/decisions/ADR-026-long-form.md)).

#### Added

- **Import** of EPUB 2 and 3 (chapters from the nav or NCX, the cover kept),
  PDF (running headers, footers and page numbers removed, hyphenation joined,
  chapters from the outline), Markdown and plain text. A scanned PDF, a
  DRM-protected EPUB and an oversized archive are refused with the reason.
  What the importer had to guess is kept as import notes.
- **The script**: front matter for title and author, `# Title` per chapter,
  blank lines between paragraphs, `@name:` or `@name(note):` to give a
  paragraph to a character with a direction note. `parse(render(book))` is
  the identity, property-tested. A bad script is refused with its line.
- **The `narrate` job**: plan, render, assemble, export. Paragraphs are
  spoken one at a time and checkpointed; chapters are laid out with set
  pauses and padded so the watermark runs unbroken through the book; the
  `.m4b` is AAC 64 kb/s at −18 LUFS with ffmpeg's chapter and tag metadata.
  The provenance manifest names every voice and its consent record.
- **Batches**: many files with one cast and one progress. A file that
  cannot be imported is recorded with its reason; the rest go ahead.
- **API**: `/v1/books` (import from a path or upload, script, cast, render,
  export, provenance, chapter marks, cover, delete) and `/v1/batches`.
- **CLI**: `voxforge narrate`, `voxforge books list|show|script|edit|cast|render`
  and `voxforge batch`, with voices named as in `voxforge voices list`.
- **The Narrate screen**, replacing the Library placeholder: import, import
  notes, the cast table, the script beside its chapter tree, render progress
  by stage, and a player with chapter marks. In en, de and ar.
- `scripts/bench-m9.py`, which measures a full render and one-paragraph
  edits with the real Piper engine and ffmpeg.

#### Changed

- **e2e**: the dictation overlay is audited again (the helper waited for a
  landmark it does not have), and axe runs with reduced motion so colours
  are measured where they settle, not mid-transition.

#### Proven

- **A real `.m4b`**: a three-chapter, two-voice EPUB through the real
  ffmpeg; ffprobe reads the chapter titles, start times within 10 ms, the
  tags and the AAC stream, and the watermark survives the encode
  (integration test).
- **`kill -9` mid-render** loses one paragraph at most (integration test).
- **An unchanged book** speaks nothing and reuses its export; **one edited
  paragraph** speaks one paragraph and writes one chapter.

#### Known limitations

- **No OCR.** A scanned PDF is refused, not recognised.
- **PDF layout is heuristic.** Two-column pages and footnotes can need
  tidying in the script; the import notes say where headers were removed.
- **One player per book.** Chapters can be jumped to; single paragraphs
  cannot be auditioned on their own yet.
- **Batches import paths the backend can read.** The app imports one book at
  a time; batches are in the CLI and API.

### M8 — Diarization

A dub finds its speakers. Each line is attributed to `speaker-1…N` in order of
first appearance, no subtitle event holds two people's words, and the review
screen plays each speaker from the original so the editor can check, merge
and voice them ([ADR-025](docs/decisions/ADR-025-diarization.md)).

#### Added

- **The `diarize` engine**: sherpa-onnx with pyannote's segmentation-3.0 and
  3D-Speaker CAM++ embeddings, CPU only, no account, in the default compose
  stack (`engine-diarize`). Install the model pair with
  `voxforge models install diarize pyannote-seg3-campplus`.
- **The `diarize` stage**, between transcribe and segment, checkpointed like
  every other stage. It reads the vocals stem when separation is on. A
  missing engine or model is refused at stage 1 with the fix.
- **Speakers at creation**: `speakers` is `"auto"` (the default), a count from
  1 to 20, or 1 to skip detection and get M7's output. `voice_pool` hands
  voices to the speakers found, round-robin by first appearance. In the CLI:
  `voxforge dub --speakers auto|N`, with `--voice` repeatable.
- **Review**: each speaker shows their lines and speech time, a Hear button
  plays their longest line from the original audio
  (`GET /v1/dubs/{id}/speakers/{speaker}/sample`, at most 8 s), and "Same
  person as…" merges one speaker into another
  (`POST /v1/dubs/{id}/speakers/{speaker}/merge`). In the CLI:
  `voxforge dubs speakers` and `voxforge dubs merge-speaker`. All of it in
  en, de and ar.
- `scripts/spike-m8-diarize.py`, which scores DER and RTF on VoxConverse and
  chose the models and the threshold.

#### Changed

- **Subtitle segments break at every change of speaker**, before any length
  rule is applied.
- The setup warning that every speaker gets one voice is replaced by what was
  found, and a request to listen.
- Speakers in the dub API are listed in order of first appearance, not by
  name, so `speaker-10` no longer sorts before `speaker-2`.
- A merge that returns a line to the dub's own voice reuses the audio the
  first dub made for it, because its speech address is the same (ADR-023).

#### Proven

- **Accuracy, held out:** 6.0% DER with automatic counting, 5.1% when told
  the count, on 32 VoxConverse recordings (3.41 h) not used for tuning.
- **Speed:** RTF 0.042 on the desktop i7-6700K, about 25 s per 10 minutes of
  audio, inside the 30 s budget.
- **End to end:** a 179 s interview installed its models and diarized in
  under 12 s through the real dub pipeline.
- **`kill -9` inside `diarize`** resumes at the stage without transcribing
  again (integration test).
- **"One speaker"** skips detection and gives M7's output.

#### Known limitations

- **Accuracy outside English is unmeasured.** VoxConverse is mostly English
  broadcast speech.
- **Overlapping speech gets one voice**: the word goes to whichever speaker
  covers more of it.
- **Speakers are set at creation in the CLI and API only.** The app has no
  dub creation screen yet; its review screen covers listening, merging and
  voicing.
- **Host-mode engines do not start on Windows**: manifests name
  `.venv/bin/python`, and a Windows venv keeps it in `.venv\Scripts`. This
  affects every engine and predates M8; the container runtime is unaffected.

### M7 — Incremental re-dub and the directorial layer

An edit is heard in seconds, not after a re-render. Each line's translation,
speech and fit are content-addressed and stored, the voice track is kept and
patched in place, and the export rebuilds behind it
([ADR-023](docs/decisions/ADR-023-incremental-redub.md)).

#### Added

- **The `redub` job**: plan, translate, synthesize, fit, patch. It compares
  each line's stored addresses with the ones it would have now and rebuilds
  only what changed. Saving a line queues it; edits made while one is waiting
  join it.
- **A persistent voice track**, laid out on the watermark's hop grid so a
  patched track is byte-identical to one built from scratch. Lines that do not
  move are not touched. A marker file makes a patch killed halfway finish on
  the next run.
- **The `export` job**: the mux, in the background. It gives way to a re-dub:
  ffmpeg is stopped and the export queued again behind it. The download says
  when it is behind the edits (`X-Export-Stale`).
- **Direction notes** on a line, compiled once when saved
  ([ADR-024](docs/decisions/ADR-024-direction-notes.md)). Offline, a rules
  vocabulary turns "a bit slower, urgent" into speed, pacing and variation
  settings, and says which words it did not understand. With the ADR-014
  endpoint configured, the note is compiled there and its tone reaches the
  translation. An endpoint that fails falls back to the rules.
- **Speakers by hand**: relabel a line, and give each speaker a voice
  (`PUT /v1/dubs/{id}/speakers/{speaker}`). Changing a voice re-dubs that
  speaker's lines and no others.
- **The review UI**: direction fields with what was applied, a re-dubbing
  badge until the track moves, play-this-line, a voice track preview
  (`GET /v1/dubs/{id}/preview`, with ranges), and a speakers panel.
- **`voxforge dubs list | show | redub [--wait]`**. The plan had these under
  `voxforge dub`; they became their own group because `dub` already takes a
  file as its argument.

#### Changed

- **Diarization is now M8** (ADR-020 amendment). The later milestones moved
  one number on, M8–M11 becoming M9–M12.
- The dub job keeps its voice track and records each line's addresses, so an
  M6 project's first re-dub adopts its translations instead of redoing them.

#### Proven

- **A one-word edit in a two-hour, 1,309-line dub is playable in 1.29 s
  (median), 1.98 s (p95)**, against the plan's 5 s, on dev-win
  ([benchmarks](docs/benchmarks.md#re-dub--m7)). One line is rewritten on the
  track per edit. An edit that pushes later lines back costs about 44 ms per
  moved line, measured on a project with 43% of its lines already late.
- A patched track is byte-identical to a fresh build, after edits, speaker
  changes, removed lines, and pushed-back neighbours.
- A worker killed mid-patch, with garbage written over the line and no address
  recorded, leaves a track the next re-dub repairs to the fresh build
  (`tests/integration/test_redub_kill_and_resume.py`).

#### Fixed

- **Claiming a job raced with cancelling it.** The worker read the oldest
  queued job, then wrote `running` over it, even if it had been cancelled in
  between. The schema's check refused the write and the worker carried on, so
  nothing was corrupted, but M7 made the race routine: every edit cancels the
  queued export. The claim is now a compare-and-set, and the next job is
  tried when it loses. Found by the benchmark.
- The M6 kill test read the output path from the job result. A dub's result
  carries every line and is stored truncated past the ledger's 8,000
  characters, which the addresses M7 adds reached even for six lines. It reads
  the project row now.

#### Known limitations

- **Speakers are not detected.** Every line starts as one speaker until M8.
- **Rules are English.** A note in another language compiles to nothing
  offline and says so; the endpoint handles any language.
- **No voice takes instructions yet.** The note's `instruct` text is stored
  for the Tier-1 engines of M11; Piper hears speed and variation only.
- **A dub job's result is truncated** for any real-length project, as it was
  in M6. The project row and its lines are the record.

### M6 — Dubbing v1

A video goes in. Out come a dubbed video, its subtitles in both languages, and
a provenance manifest. All nine stages run offline once the models are
installed, and each is checkpointed.

#### Added

- **The dub job's nine stages**: ingest, demux, separate, transcribe, segment,
  translate, synthesize, fit, mux. Stage 1 refuses, within a second, anything
  that would otherwise fail late: no audio track, no ffmpeg, a language pair no
  installed model translates, separation with no separator running, a voice
  that does not speak the target language, an unmarked dub with no reason.
- **Offline translation**: Opus-MT through CTranslate2 in its own engine
  container ([ADR-019](docs/decisions/ADR-019-machine-translation-engine.md)).
  en→de and en→fr ship in the catalog. The models are Helsinki-NLP's original
  Marian archives, converted on first load with no PyTorch. ADR-019's
  reflect/adapt chain runs through the ADR-014 endpoint when one is
  configured, and is reported as unavailable when not.
- **Subtitles under Netflix's rules** (≤ 42 characters a line, ≤ 2 lines,
  ≤ 17 characters a second, minimum duration), exported as SRT, VTT or
  dual-language SRT.
- **A three-column review** of source, literal and adapted text, with a
  subtitle lint panel. A human edit survives a re-run, and it is what gets
  spoken.
- **Speech in the target language** from M2's synthesis, checkpointed per line
  by content address. A resumed dub renders only the lines it is missing, and
  a repeated line is rendered once. Two voices were added for it: Thorsten
  (German, CC0) and SIWIS (French, CC-BY-4.0).
- **Fitting each line into its shot** with ffmpeg's `atempo`: compress up to
  15%, then borrow the following silence, then report the overflow for a human
  to fix ([ADR-022](docs/decisions/ADR-022-time-stretch.md)).
- **The mix and mux in one ffmpeg call.** The picture is copied, never
  re-encoded. The voice goes over the separated bed at `bed_level`, the audio
  is AAC, and the voice track is watermarked. A dub with no voice makes
  subtitles only.
- **Optional source separation**: Demucs `htdemucs`, in an image built only
  under the `separation` compose profile
  ([ADR-020](docs/decisions/ADR-020-separation-and-diarization.md)).
- **ffmpeg in the api image**: a dated BtbN LGPL build, checked against its
  SHA-256 at build time ([ADR-021](docs/decisions/ADR-021-ffmpeg-acquisition.md)).
- **Getting media in and out**: `POST /v1/dubs/uploads`, `GET
  /v1/dubs/{id}/output` and `…/output/provenance`, plus `voxforge dub`
  (with `--wait`) through `scripts/voxforge`.

#### Fixed

- `.gitignore` ignored `services/core/src/voxforge_core/media/` along with the
  top-level `media/` folder it was written for, so a new module there would
  have been left out of a commit without a word.

#### Proven

- A worker killed inside stage 7 costs at most one line: transcription is not
  repeated, and every line is rendered once except the one in flight
  (`tests/integration/test_dub_kill_and_resume.py`). With piece reuse switched
  off, the test fails.
- The watermark survives the dub. Marked a line at a time on the track's own
  chip sequence, the voice measured 0.093 before encoding, 0.091 after AAC, and
  0.044 / 0.040 over a noise bed at 0.5 / 1.0, against a 0.035 threshold.
  Marking the lines separately, without that alignment, measured as unmarked.
- Stages 6 to 9 take about a minute per ten minutes of video on dev-win
  ([benchmarks](docs/benchmarks.md#dubbing--m6)).

#### Known limitations

- **One voice speaks for everyone.** Diarization is deferred (ADR-020). Every
  segment carries a speaker field so M7 migrates nothing.
- **English into German or French only**, the pairs with a catalog model and
  a voice. A catalog test fails if a translation target has no voice.
- **Separation is slow**: RTF 1.39 on dev-intel, more than the whole §2
  budget, which is why it is opt-in.
- **A loud bed thins the watermark** in the final mix. The voice track itself
  is always marked and the manifest says so. It does not promise that every
  mix detects.
- **Not yet run in a container.** The dubbing container tests (end to end, and
  offline with byte-identical output) and a 10-minute end-to-end wall clock
  need Docker, and this machine has none. They run in CI's Linux job.

### M5 — Containerised deployment

A milestone the specification did not have. Deployment on Docker became a
requirement after M4, and it was inserted before dubbing so the three engines
dubbing adds are built as containers from the start. Every later milestone
moved down by one.

#### Added

- **`docker compose up` runs everything**: an api container (the backend, its
  job worker as a child process, and the CLI) and one container per engine
  ([ADR-018](docs/decisions/ADR-018-containerised-runtime.md)).
- **An engine gateway**, stdlib-only, as every engine image's entrypoint. It
  spawns the unchanged engine module once per connection and kills it when the
  connection ends, which carries M0's parent-death pipe across a socket. The
  engine's stderr and exit code travel back behind control-character prefixes
  no JSON line can start with, so a crash still arrives with its explanation.
- **A second engine transport with the same contract.**
  `voxforge_core.engines.remote.RemoteProcess` presents a gateway connection
  with the shape of a `Popen`, so the supervisor's crash, timeout, and desync
  handling is shared rather than rewritten. The whole supervisor test suite now
  runs against both transports.
- **The boundary as a unit test.** `tests/unit/test_compose.py` fails if the api
  is ever published beyond `127.0.0.1`, if an engine publishes a port or joins
  a network with a route out, if anything is privileged or keeps a capability,
  or if a base image is not pinned by digest. It was checked against a mutated
  `compose.yaml` and fails as it should.
- **The desktop shell starts the stack** and says why when it cannot: Docker
  missing, Docker stopped, still building images, or docker's own error. The
  UI shows the reason in place of "unreachable".
- **`scripts/voxforge`** runs the CLI inside the api container, rewriting
  paths in `./media`, the one read-only host folder the containers can see.
- **Container integration tests**, opt-in locally (`VOXFORGE_DOCKER_TESTS=1`)
  and a CI job on Linux. They cover the loopback publish, engines with no route
  out, non-root containers, a killed engine container, a killed api resuming
  its job, and real synthesis and transcription across containers.
- **`docs/install-docker.md`** and **ADR-018**, with amendments to ADR-003 and
  ADR-011 rather than edits to them.

#### Fixed

- **Engine side-channel files were written to the backend's `/tmp`.**
  Synthesis and dictation handed the engine a path in the system temporary
  directory, which in the container runtime exists only in the backend's
  container, so every synthesis behind a gateway would have failed. Those
  files now go to `Settings.scratch_dir` on the shared volume, and a test
  asserts the location. Found by asking, for every path in an engine message,
  which container can open it.

#### Changed

- The backend binds the container's interfaces inside a container
  (`Settings.bind_host`, derived from `VOXFORGE_RUNTIME`, still not a setting).
  On a host nothing changed: loopback only, with no variable that widens it.
- Milestones after M4 are renumbered: dubbing is M6, hardening is M11.

#### Known limitations

- **None of the images has been built yet.** The development machine for M5
  had neither Docker nor a Rust toolchain. The Dockerfiles, `compose.yaml`, the
  container tests, and the shell's Rust changes all run for the first time in
  CI. Everything that could be checked without them was: 82 new Python tests,
  the compose boundary test, and the web suite.
- **No GPU override.** The Tier-0 images have no CUDA libraries and Tier 0 is
  CPU-only, so a `compose.cuda.yaml` would advertise a capability nothing has.
  It arrives with the Tier-1 engines in M10.
- **Containers cannot use Apple's GPU**, so on macOS everything is CPU-only.
- **Docker Desktop is now a prerequisite** on macOS and Windows. That is heavy
  for the non-technical user in spec §1, and M11's onboarding has to carry it.
- **`/v1/transcribe` takes a path inside the container.** Host files reach it
  only through `./media`. Upload routes arrive with dubbing in M6.
- **A packaged desktop app needs a checkout** (or `VOXFORGE_COMPOSE_FILE`)
  until M9 publishes images.
- **Image sizes are unmeasured.** The README says "several GB" and no more.

### M4 — Job engine

#### Added

- **A durable job queue.** Jobs, ordered stages, and a per-job monotonic event
  log in one transaction boundary per state change, so a client can never see
  an event for a transition the database does not have.
- **A separate worker process**, supervised exactly as engines are, making the
  process tree three deep: backend → worker → engine. The M0 parent-death pipe
  extends down all of it.
- **Resume after `kill -9`** (gap G3). Checkpoints are content-addressed, so a
  stage whose inputs changed re-runs automatically — the same mechanism M6's
  incremental re-dub needs, a milestone early.
- **Per-item checkpointing**, going past spec §9's per-stage requirement:
  a `kill -9` forty minutes into a narration costs one sentence, at **3.08 ms**
  per item (median of seven) against roughly 600 ms of synthesis.
- **Cancellation that reaches the engine.** A running job goes to `cancelling`
  and only reports `cancelled` once the worker confirms its subprocess is gone.
  A looping stage stops between items; a stage that is one long call — an hour
  of transcription — is interrupted by a watchdog that stops the engine, and
  the resulting crash is reported as a cancellation rather than a failure.
- **SSE with `after_seq` replay.** The stream's `id:` is the durable sequence
  number, so a browser reconnects and resumes by itself.
- **Job routes**, a **job timeline screen**, and **`voxforge jobs`** — which
  reads the database rather than the API, because the moment you want it is the
  moment the backend is misbehaving.
- **Spans, Prometheus metrics, and JSON logs**, all in-process behind a flag,
  with **no OTLP exporter in the tree** and a CI check that fails if one
  appears. Job metrics are read from the store at scrape time, because the
  process that runs jobs is not the one that serves `/metrics`.
- **ADR-015** (worker process), **ADR-016** (job store), **ADR-017**
  (observability).

#### Fixed

- **The packaged desktop app could never reach the backend.** The UI used
  relative URLs, which the Vite dev proxy served in development and which
  cannot work under `tauri://` — `/healthz` returned `index.html` with a 200
  and the UI reported "malformed JSON" while the backend was fine. Broken since
  M0 and invisible to every test, because they all either stub `fetch` or run
  against the dev server.
- **Every API timestamp lost its timezone.** SQLite honours
  `DateTime(timezone=True)` on write and drops it on read, so the API emitted
  naive UTC — and `new Date("2026-08-27T20:26:22")` in a browser parses that as
  *local* time, four hours out here and differently wrong elsewhere. Fixed at
  the column type, so takes and transcripts are covered too. Invisible to every
  test until now, because they all compared datetimes to other datetimes from
  the same source.

#### Proven

- **A SIGKILLed worker leaves nothing behind**, and neither does a SIGKILLed
  backend — verified through real processes, and verified to fail when the
  parent-death pipe is removed.
- **Resume does not repeat work.** Measured with an append-only log rather than
  by counting output files: the first version of that test counted files and
  passed with resume switched off entirely.

#### Learned

- **A negative guarantee needs a check that would notice its violation.**
  ADR-017 says no exporter ships; a grep over the lockfile and the source, plus
  a test that asks the interpreter, is what keeps that true.
- **Run the thing.** Four bugs this milestone were found by using the software
  rather than by testing it: the packaged app's backend URL, `jobs list`
  reporting 0% for a job that was 56% done, every API timestamp arriving
  without a timezone (so a browser read it four hours out), and `/metrics`
  reporting nothing about jobs because the worker's counters live in another
  process.
- **A benchmark without a spread is a guess.** The first M4 numbers were a
  single run; the next came back 2.6× slower because the machine was busy. The
  published figures are medians of seven with their observed range.
- **A test that can litter the process table will.** Two workers from a red
  test run were still alive ninety minutes later, adopted by init, because the
  failing assertion came before the cleanup. Spawning now goes through a
  fixture that stops them however the test ends.

### M3 — Transcribe and dictate

#### Added

- **Tier-0 ASR via faster-whisper**, in its own environment. RTF **0.082** for
  `tiny.en` and **0.310** for `base` multilingual on a 2016 Intel CPU, with
  word-level timestamps — which spec §5 assigned to a Tier-1 engine.
- **Live dictation** behind a global shortcut, in an always-on-top overlay,
  with text stabilising as the model gains context.
- **Transcript cleanup**: a rules pass that needs no network, plus an optional
  OpenAI-compatible endpoint for vLLM or Ollama.
- **Endpoint address classification** — this machine, this network, or outside
  — with proportionate warnings and a server-side acknowledgement gate.
- **`voxforge transcribe`** with txt, srt, and vtt output.
- **Transcribe route** with dictation and stored transcripts.
- **SRT and VTT export.**
- **ADR-012** (ASR engine), **ADR-013** (dictation scope), **ADR-014** (cleanup
  endpoint).

#### Proven

- **The engine boundary generalises.** Two engines now coexist with
  incompatible pins of both `onnxruntime` and NumPy's major version, and
  neither reaches the backend. That was ADR-011's claim and M3's stated test of
  it.

#### Known limitations

- **Dictation is not "system-wide"** as spec §1 words it. Text goes to the
  clipboard; nothing is typed into other applications. ADR-013 explains why,
  and the README says so plainly.
- **SRT and VTT are valid, not compliant.** Netflix line-length and
  reading-rate rules arrive in M5. The export carries a header saying so.
- **Word error rate is unmeasured.** It needs a labelled fixture set, which the
  M10 eval harness builds.
- **Whisper hallucinates over silence.** Suspect segments are flagged, never
  removed — dropping them would take real quiet speech with them.
- **Cleanup endpoints are unverifiable.** VoxForge can classify the address it
  dials; it cannot know what the software there does with a transcript.

### M2 — Synthesize

The first milestone that produces audio.

#### Added

- **Tier-0 TTS via Piper**, running in its own subprocess with its own virtual
  environment. Measured at a real-time factor of **0.297** on a 2016 Intel CPU.
- **Sentence-level streaming** over WebSocket. First chunk in **0.06–0.09 s**,
  against spec §3's 400 ms target.
- **Voice profiles with a mandatory consent record**, enforced by the form, the
  API schema, the service, and a database constraint.
- **Watermarking on by default**, with the detector shipped in the app and the
  CLI. Marked audio survives level changes, clipping, trimming from anywhere, a
  sub-frame offset, and a 16-bit round trip; numbers in `docs/benchmarks.md`.
- **Provenance manifests** carrying engine, model hash, consent class,
  watermark scheme, and their own disclaimer.
- **Content-addressed model cache** with resumable downloads, an accurate ETA,
  reference counting, and safe eviction.
- **Engine registry** that refuses jobs an engine cannot do, naming the
  capability and every candidate that lacked it.
- **`voxforge` CLI**: `say`, `detect`, `voices`, `models`, with JSON output and
  exit codes that mean something.
- **Voices, Synthesize, and Settings screens.**
- **SQLAlchemy 2.0 + Alembic**, with a test asserting migrations and models
  agree.
- **ADR-008** through **ADR-011**, plus amendments to ADR-003 and ADR-004.

#### Changed

- **Python 3.11, not 3.12.** ONNX Runtime ships no macOS `x86_64` wheel for
  3.12 that installs on macOS 12, so on 3.12 the Tier-0 engine cannot run on
  the tier gap G7 exists to support. CI still exercises both.

#### Corrected

- **Tier 0 does not clone at all.** ADR-004 originally said cloning fidelity
  would be *below* the §1 bar. Every permissively licensed CPU ONNX engine is
  fixed-speaker: there is no cloning until M9. Recorded as an amendment rather
  than a quiet edit.
- **Disk before M2 was overstated.** M0 and M1 said ≥60 GB, assuming torch
  checkpoints. Tier-0 ONNX weights needed roughly 2 GB. The 60 GB figure stands
  for M9.
- **`piper-tts` is GPL-3.0-or-later, not MIT** as the M2 plan claimed.

#### Known limitations

- **No voice cloning** until M9, and the README says so.
- **Piper is audibly synthetic.** Adequate to build the pipeline against, not
  adequate for §1's "professionally dubbed" bar. No claim is made before the
  M10 eval harness produces a number.
- **The watermark is not forensic-grade.** ADR-009 states the threat model. It
  fails against heavy noise, time-stretching, and a determined attacker.
- **Lossy-codec watermark survival is unverified.** ffmpeg is not installed on
  the development machine; measurable from M5.

### M1 — Design system and shell

The vocabulary every feature milestone is assembled from. No product features.

#### Added

- **Two-layer token system.** Raw scales in `tokens.css`, semantic mapping per
  theme in `themes.css`; components reference only the semantic layer. Dark by
  default, light under both an attribute and the system media query.
- **Contrast as a unit test.** 179 assertions covering every semantic pair in
  both themes against WCAG 2.2 AA. It found thirteen failures on its first run,
  before a single component existed.
- **The fifteen primitives** from spec §4: Button, Badge, Panel, Progress,
  Field, Input, Select, Slider, Tabs, Segmented, Menu, Dialog, Tooltip, Table,
  Waveform. Each with its own stylesheet and tests.
- **English, Arabic, and German**, with `lang` and `dir` applied before first
  render, logical properties enforced by a build check, and typed catalog keys.
- **Navigation shell** with six sections, empty states naming the milestone
  that fills each, a working skip link, and theme and language controls.
- **`/gallery` route** rendering every primitive in every state — the surface
  the accessibility audit runs against.
- **Playwright with axe**: 49 tests over seven routes × four theme and locale
  combinations, plus overlay states, keyboard behaviour, and layout integrity.
- **`scripts/check-css.sh`** enforcing logical properties and semantic-token-only
  usage in component styles.
- **ADR-005** (gallery route over Storybook), **ADR-006** (CSS Modules and
  custom properties), **ADR-007** (react-i18next).
- **`docs/benchmarks.md`** with the first measured numbers.

#### Known limitations

- **The WebKit audit runs only in CI.** Playwright installs no browser on macOS
  12, so the development machine can prove the audit passes in Chrome and no
  more. WebKit is the engine the Tauri shell actually uses.
- **Locale catalogs have not had native review.** They are structurally
  complete and tested for completeness; terms of art like "take", "stem", and
  "diarization" need a native speaker before any release claims support.
- **No bundle-size budget.** A limit set before there is a feature workload to
  size it against would be arbitrary. M2 sets one.

### M0 — Skeleton

The scaffolding every later milestone lands in. No product features.

#### Added

- **Monorepo** with three overlapping workspaces sharing one tree: pnpm for
  `apps/*` and `packages/*`, uv for `services/*`, and a root Cargo workspace so
  the Tauri crate shares a single `target/` directory.
- **FastAPI backend** with `GET /healthz` and a frozen settings model. Binds
  `127.0.0.1` only; the host is a property rather than a field, so no
  environment variable can widen it before the M8 auth gates exist.
- **`voxforge_core.paths.safe_join`**, the path-traversal guard required by
  spec §7 — table-tested against separators, drive letters, Windows reserved
  device names, trailing dots, and NFKC-unstable strings, and fuzzed with
  Hypothesis.
- **React 19 + Vite + TypeScript UI** with a backend status route, strict mode
  from the first commit, and an accessibility floor (live region, accessible
  names, no colour-only state, `prefers-reduced-motion`).
- **Tauri v2 shell** that opens a window, spawns the backend, and shuts it down.
- **`scripts/bootstrap.sh`** provisioning CPython 3.12 through uv into an
  app-owned virtualenv, verifying afterwards that the system interpreter is
  unchanged.
- **CI** for three operating systems and four runners, plus
  `scripts/ci-local.sh` running the same command set locally.
- **`scripts/check-file-size.sh`** enforcing the 400-line limit (spec rule 4)
  and the 1 MB fixture limit (spec rule 9).
- **ADR-001** through **ADR-004**: license, Tauri vs Electron, Python
  environment strategy, and the Tier-0 engine tier.

#### Changed from the specification

- **Tier 0 is the ONNX/GGUF CPU tier**, not a torch-based cloning model
  (ADR-004). PyTorch no longer publishes macOS `x86_64` wheels, so torch engines
  cannot install on the development machine at all. Gap G7 is promoted from
  fallback to default; torch engines become Tier 1.

#### Known limitations

- **CI has never executed.** The repository is local-only with no remote.
  `scripts/ci-local.sh` is the enforceable gate.
- **Backend shutdown kills the direct child only.** Sufficient now; must become
  a process-group kill in M2 when engines get their own subprocesses.
- **The GPU latency targets in spec §1 are unmeasured.** The development machine
  has no CUDA and no MPS. They are left unpublished rather than estimated.
- **`rust-toolchain.toml` is advisory locally.** It is a rustup feature and a
  Homebrew toolchain ignores it. rustup becomes required at M10.
