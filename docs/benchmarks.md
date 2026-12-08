# Benchmarks

Every number here names the hardware it was measured on, per spec §11. A figure
without a machine beside it is not a benchmark, and no number appears here
before it has been measured.

## Reference machines

| ID | Machine | Notes |
|---|---|---|
| **dev-intel** | MacBook Pro, Intel i7-6820HQ (4C/8T, 2.7 GHz), 16 GB RAM, Intel HD 530 + Radeon Pro 455, macOS 12.7.6, x86_64 | The development machine. No CUDA, no MPS. Represents the G7 tier. |
| **dev-win** | Desktop, Intel i7-6700K (4C/8T, 4.0 GHz), 32 GB RAM, Windows 10 Enterprise, x86_64 | Used from M6. Native binaries of the versions the images pin, run on the host: Docker is not installed on it, so container overhead is not in its numbers. |
| _apple-silicon_ | — | **Not yet available.** The §1 latency target of ≤5 s per sentence is unmeasured. |
| _cuda-midrange_ | — | **Not yet available.** The §1 target of ≤3 s per sentence is unmeasured. |

Two of the three quality bars in spec §1 cannot be measured at all until
hardware exists to measure them on. They are recorded as unmeasured rather than
estimated.

## Synthesis — M2

Measured on **dev-intel** with Piper `en_US-lessac-medium` (63 MB, 22 050 Hz).

| | |
|---|---|
| Model load | 1.85 s |
| Synthesis, 85-character sentence | 1.59 s → 5.36 s of audio |
| **Real-time factor** | **0.297** — 3.4× faster than realtime |
| Full request, warm engine | 2.25 s → 3.59 s of audio |
| **Streaming, first chunk** | **0.09 s** |

Spec §3 asks for a first audio chunk under 400 ms. Sentence-level streaming
delivers it in 90 ms on a ten-year-old Intel CPU — comfortably inside the
target, which is why token-level streaming stayed deferred.

Spec §1's targets of ≤5 s on Apple Silicon and ≤3 s on mid-range CUDA remain
**unmeasured**: no such hardware is available. The x86 CPU number above is what
this project can honestly report.

## Transcription — M3

Measured on **dev-intel** through the shipped engine and the shipped model
cache, not through a library call. Greedy decoding, a warm-up pass discarded,
best of three.

| Model | Size | Load | RTF | |
|---|---|---|---|---|
| `whisper base` (multilingual) | 148 MB | 2.51 s | **0.310** | 3× realtime |
| `whisper tiny.en` | 78 MB | 2.87 s | **0.082** | 12× realtime |

`base` is the Tier-0 default despite being slower, because M6's dubbing has to
transcribe a source language that is not English by definition. Both remain
one-click installs.

An earlier measurement of `base.en` read 0.168, and the gap to `base`'s 0.310
is real: the multilingual model is genuinely slower than the English-only one
of the same size. Multilingual capability is being paid for in speed, and both
figures are recorded rather than the flattering one.

**A methodology note.** The first RTF reading taken during M3 planning was
1.066, which would have made live dictation look marginal. It was warm-up
contamination — the first decode after loading pays lazy initialisation. Every
figure above discards a warm-up pass. The difference between the two
methodologies was a factor of twelve, which is larger than any difference this
table reports between models.

### Dictation

| | |
|---|---|
| First partial | ~1.0 s after speech starts |
| Transcription cadence | every 1.0 s |
| Window ceiling | 15 s, trimmed as text commits |
| Full-recording retention | 10 minutes (~38 MB at 16 kHz) |

**Not measured:** word error rate. It needs a labelled fixture set, which the
M12 eval harness builds. Transcription of VoxForge's own synthesized speech is
word-perfect, and that is a much easier case than real recorded speech — so it
is reported here as a smoke test rather than as an accuracy figure.

## Job engine — M4

`uv run python scripts/bench-m4.py`, seven runs, median with the observed
range. The range is printed because the first draft of this section quoted a
single run and the next one came back **2.6× slower** — the machine had a
backend, a dev server and the app on it. A number with no spread beside it is a
number that has not been checked.

Even at rest this laptop's load average sat near 5, so these are upper bounds
on a quiet machine rather than best cases.

| | median | range |
|---|---|---|
| Create a job (two stages plus its first event) | **5.35 ms** | 3.43 – 7.27 |
| Commit one item of progress | **3.08 ms** | 2.48 – 6.00 |
| Replay 105 events for one job | **4.07 ms** | 3.16 – 7.11 |
| Recovery scan across 50 jobs | **6.29 ms** | 4.73 – 8.33 |

### What the per-item number means

3.08 ms per item is the price of ADR-016's within-stage checkpointing, paid
once per sentence. Against the measured TTS cost — RTF 0.297, so roughly
600 ms of work for a two-second sentence — that is **about half a percent of
overhead**, in exchange for a `kill -9` costing one sentence instead of the
whole render. A 500-sentence narration spends around 1.5 seconds in total on
checkpointing and protects forty minutes of work.

It would be the wrong trade at a finer grain: checkpointing per audio frame
would cost more than the synthesis it protects.

### Durable writes

| | median | range |
|---|---|---|
| Plain 200 KB write | 0.53 ms | 0.42 – 0.63 |
| Durable write (temp file, fsync, rename, fsync dir) | **0.96 ms** | 0.83 – 1.44 |
| Overhead | 0.49 ms (≈1.8×) | 0.30 – 0.92 |

**That number is honest about macOS, not about durability in general.** Here
`fsync` returns once the data reaches the drive, without waiting for the
drive's own cache; forcing that needs `F_FULLFSYNC`, which costs tens of
milliseconds and is deliberately not used. So a completed stage survives a
process crash, a `kill -9`, and a kernel panic — but a power cut in the wrong
millisecond can still lose it on this platform. Gap G3 names `kill -9`, which
is fully covered, and the atomic rename that prevents a *torn* file holds
either way.

On Linux the same call is a real device flush and the number would be larger.
There is no Linux machine in this project, so that is unmeasured.

## Source separation — M6 spike

Measured on **dev-intel** against a synthetic 600 s stereo 44.1 kHz fixture.
Demucs' runtime is a function of duration rather than content, which is what
makes a synthetic fixture valid *for timing*. **No quality claim is made from
it** — separation quality on real material is unmeasured.

`demucs==4.0.1`, `torch==2.2.2`, `numpy==1.26.4`, `OMP_NUM_THREADS=8`.

| Model | Structure | Wall | **RTF** |
|---|---|---|---|
| `htdemucs` (default) | bag of 1 | 831 s | **1.39** |
| `mdx_extra_q` | bag of 4 | 1563 s | **2.60** |

Peak memory 778 MB, comfortably inside the §9 8 GB budget.

**The quantised model is slower, not faster.** Quantisation shrinks the model
on disk; it does not reduce compute, and `mdx_extra` is an ensemble of four
models that each run a full pass. This was measured because it was assumed
otherwise.

**What it means for the §2 north star.** A 10-minute video dubbed in under 10
minutes of wall clock cannot include separation on this machine: the fastest
model measured spends 13.9 minutes on that stage alone, before ASR,
translation, synthesis, or mux. Even a hypothetical single-model variant twice
`htdemucs`'s speed would consume 7 of the 10 minutes. See the
[ADR-020 amendment](decisions/ADR-020-separation-and-diarization.md).

Two caveats on the numbers themselves. The `htdemucs` run overlapped the test
suite for roughly two minutes and is therefore slightly pessimistic; the
`mdx_extra_q` run had the machine to itself. And **dev-intel is the slowest
target in the support matrix** — a ten-year-old CPU with no MPS and no CUDA.
These figures are close to a worst case, not a typical one, which is why the
amendment makes separation opt-in rather than removing it.

## Dubbing — M6

Measured on **dev-win** with the components the images pin: Opus-MT en-de
(int8 CTranslate2), Piper `de_DE-thorsten-medium` on piper-tts 1.7.0, and the
api image's ffmpeg (BtbN n8.1.3 LGPL; its win64 build of the same release).
The 10-minute column is 150 lines, one every 4 s.

| Stage | Per unit | 10-minute dub |
|---|---|---|
| 6 · translate, beam 4, one line per call | 53 ms/line (load 0.29 s) | ≈ 8 s |
| 7 · synthesize | 0.13 s/line, **RTF 0.055** (load 0.6–1.3 s) | ≈ 19 s |
| 8 · fit (`atempo` + resample to 44.1 kHz) | 58 ms/line | 8.7 s |
| 9 · lay out and watermark the voice track | — | 4.4 s |
| 9 · mux, voice only (picture copied, AAC 192k) | — | 17.3 s |
| 9 · mux over a stereo bed at 0.8 | — | 13.0 s |

**Stages 6 to 9 take about a minute for ten minutes of video.** The §2 budget
is ten minutes for the whole dub, so the tail of the pipeline is not where it
goes. ASR is (M3's numbers above, on dev-intel; this machine has no whisper
environment), and separation would be if it were on (RTF 1.39, which is why it
is opt-in).

How these were measured, and their limits:

- Stage 7 timed ten distinct German sentences, warm, twice: 1.27 s and 1.26 s
  for 23 s of audio. This RTF is not comparable to M2's 0.297: that was a
  different machine and an older Piper.
- Stages 8 and 9 used synthetic lines (noise under a syllable-rate envelope,
  2.6 to 4.2 s each). Their cost depends on duration, not content, which makes
  that valid for timing and for nothing else.
- Muxing a voice alone measured slower than muxing it over a bed, three runs
  out of three (17.3–17.5 s against 13.0 s). It is reported as measured rather
  than explained.
- No figure here includes Docker Desktop's file-sharing or virtualisation
  overhead. That is the CI Linux job's to measure, and it is not yet recorded.

### Watermark through the dub

From [ADR-022](decisions/ADR-022-time-stretch.md): lines fitted with `atempo`,
marked a line at a time, muxed to AAC 192k and decoded. Threshold 0.035.

| | Confidence |
|---|---|
| Voice track before encoding | 0.093 |
| Voice only, after AAC | 0.091 |
| Over a pink-noise bed at 0.5 / 1.0 | 0.044 / 0.040 |

## Re-dub — M7

`uv run python scripts/bench-m7.py`, on **dev-win**, with the CPU at 3–7% load
from other work before and after. Piper `de_DE-thorsten-medium` (piper-tts
1.7.0) as a real engine subprocess, the pinned ffmpeg, and the real `redub`
and `export` jobs on a worker loop in a thread, so its idle poll is in the
number. Edits go through `edit_line` and `requeue`, the functions the API
calls.

The project: 1,309 distinct German lines, one every 5.5 s, said in the first
4.4 s of each, over two hours. After the full build no line ran late. Twenty
lines picked at random each had one word replaced with a longer one, and the
clock ran from the edit being saved to the patched track's version moving,
which is when the preview can play it.

| One-word edit, save to playable | |
|---|---|
| median | **1.29 s** |
| p95 | **1.98 s** |
| range | 1.00 – 2.94 s (n = 20) |
| lines rewritten on the track per edit | 1, every time |

Where the median goes:

| Stage | median |
|---|---|
| plan (load the project, compare 1,309 lines' addresses) | 57 ms |
| translate (the edited text is used as is) | 112 ms |
| synthesize (one line, engine warm) | 139 ms |
| fit (`atempo` and resample) | 189 ms |
| patch (mark, write one region in place, fsync, record) | 341 ms |

The stages add up to about 840 ms. The rest is the worker noticing the job
(it polls every 0.25 s when idle) and the benchmark noticing the version
(every 5 ms).

Behind each edit the export restarts. Twenty of the twenty-one exports gave
way to the edit after them, as designed; the last one, a mux of the full
two-hour track, took **183.8 s**. The full build, with the speech already
rendered by an earlier run (`--pieces-from`), took 237 s: fit 121 s, lay out
and write the track 55 s.

### When an edit moves the lines after it

An earlier run spaced the same sentences 4 s apart, in a 3.2 s window. After
that build **766 of 1,800 lines were already running late**: the sentences
take 2.7 to 4.9 s to say. Most edits still rewrote one line (median 1.60 s),
but an edit inside a late run lengthens a line that every later line is
waiting behind, and all of them move:

| Lines rewritten | Save to playable |
|---|---|
| 1 or 3 | 1.36 – 2.26 s |
| 109 | 6.30 s |
| 457 | 20.52 s |
| 597 | 26.61 s |

That is about **44 ms for each line that moves**. A moved line has to be
marked again, because the watermark's chip sequence is aligned to where on the
track a line starts. ADR-023 accepted this (the plan's risk 3); a project in
that state is one the review screen is already flagging, line by line, as
running late. The headline above is the project as it would be shipped.

## Diarization — M8

`uv run python scripts/spike-m8-diarize.py`, on **dev-win**, sherpa-onnx 2.0.3,
4 threads. Data: VoxConverse dev (CC-BY-4.0), the diarizers-community parquet
mirror, first shard of 44 recordings. Twelve tuned the choices; the other 32
were held out. DER is frame-based (10 ms), overlap scored, 0.25 s collar,
speakers mapped one to one by the Hungarian method. RTF is wall time over
audio length.

**Embedding**, 12 recordings (0.83 h, 1 to 17 speakers), window shift 0.25:

| Embedding | DER, true count | DER, auto @0.5 | RTF |
|---|---|---|---|
| **3D-Speaker CAM++ (English, VoxCeleb)** | **3.5%** | 8.3% | 0.044 |
| 3D-Speaker CAM++ (Chinese and English) | 4.4% | 7.4% | 0.041 |
| 3D-Speaker ERes2Net (English) | 4.3% | 8.0% | 0.113 |
| NeMo TitaNet-small | 4.8% | 10.0% | 0.048 |
| WeSpeaker ResNet34-LM | 15.5% | 18.8% | — |

**Clustering threshold**, same 12, automatic count:

| Threshold | 0.3 | 0.4 | 0.6 | **0.7** | 0.8 | 0.9 |
|---|---|---|---|---|---|---|
| CAM++ English | 27.3% | 19.1% | 4.0% | **2.9%** | 3.6% | 8.0% |
| CAM++ Chinese and English | 27.4% | 13.6% | 5.0% | **3.5%** | 5.9% | 10.3% |

**Window shift**, one recording, true count: 0.1 (the sherpa-onnx default)
gave 4.6% DER at RTF 0.27; 0.25 gave 6.8% at RTF 0.04 to 0.05. The budget is
30 s per 10 minutes of audio, RTF 0.05.

**Held out**, 32 recordings (3.41 h, 1 to 10 speakers), window shift 0.25:

| Embedding | DER, true count | DER, auto @0.7 | Right count, auto | RTF |
|---|---|---|---|---|
| **3D-Speaker CAM++ (English, VoxCeleb)** | **5.1%** | **6.0%** | 16 of 32 | 0.042 – 0.046 |
| 3D-Speaker CAM++ (Chinese and English) | 6.1% | 6.2% | 13 of 32 | 0.040 – 0.041 |

Missed speech (0.7%) and false alarms (1.0%) are the same in every row, so
the differences are all speaker confusion. The choice holds out of sample:
the English model is ahead on both counts.

On held-out data the automatic count is right half the time, but a wrong
count usually means a short extra or missing cluster: it cost 0.9 points of
DER over being told the count.

**End to end**, a 179 s English interview through the real dub pipeline: the
models installed through the model manager in 3.6 s and the diarize stage
took 8.1 s (RTF 0.045). That run predates the threshold choice and found 6
speakers for 4; the merge control in the review screen exists for exactly
this.

## Narration — M9

`uv run python scripts/bench-m9.py`, on **dev-win**. Piper
`de_DE-thorsten-medium` (piper-tts 1.7.0) as a real engine subprocess, the
pinned ffmpeg (n8.1.3) for the AAC encode, and the real `narrate` job on the
worker loop. Edits go through `save_script`, the function the API calls.

The book is synthetic: 600 German paragraphs of two sentences, in 10
chapters, which Piper speaks as **76.0 minutes** of audio (610 pieces with
the chapter titles).

| Full render | |
|---|---|
| wall time | **511 s** |
| per hour of finished audio | **6.7 min** |
| plan | 0.3 s |
| render (speak 610 pieces) | 319.7 s |
| assemble (lay out and mark 10 chapters) | 39.8 s |
| export (AAC 64 kb/s, −18 LUFS, chapters, tags) | 150.3 s |
| `.m4b` size | 34.2 MB |

At that rate a 10-hour book takes about 67 minutes on this machine. The
plan's risk 2 estimated 3 hours on dev-intel from Piper's real-time factor
alone; that machine has not been measured for M9.

**Unchanged, rendered again:** 40.1 s, nothing spoken, no chapter written,
and the export reused. The script does not break that run down by stage.

**One paragraph edited**, five edits spread through the book, from the save
to a new `.m4b`:

| | |
|---|---|
| median | **122.2 s** |
| range | 119.5 – 159.8 s (n = 5) |
| spoken per edit | 1 paragraph, every time |
| chapters written per edit | 1, every time |

Where the median goes:

| Stage | median |
|---|---|
| plan | 0.2 s |
| render (one piece spoken, 609 found by address) | 3.1 s |
| assemble (one chapter) | 4.3 s |
| export | 110.3 s |

The export is nine tenths of an edit: the `.m4b` is one AAC stream, and it
is encoded again from the start of the book. Speaking and laying out the
change take under 10 s. Encoding chapters separately and joining them
without re-encoding would bring an edit near that, and is not done in M9.

An earlier run, before progress over existing pieces stopped committing
once per piece, took 52 s in render for a one-paragraph edit; about 40 s of
it was those commits (`ce90dec`). The same run's full render was 16.3 min
per hour of audio. That change does not touch speaking, so the difference
is most likely other load on the machine at the time; it was not recorded.
The figures above replace that run's.

## Interop — M10

`uv run python scripts/bench-m10.py`, on **dev-win**. Piper
`de_DE-thorsten-medium` (piper-tts 1.7.0) as a real engine subprocess and the
pinned ffmpeg, with no other load recorded.

### `.voxproj`

The two-hour project `bench-m7.py` builds: 1,309 German lines over two hours.
Its speech was reused by address from an earlier M7 run, so the build only
fitted and laid out the lines (353 s). The project was exported both ways,
each file was imported into a fresh data directory, and the full one was then
re-dubbed there.

| | Time | Size |
|---|---|---|
| Export, full (3,129 audio files: speech, fitted and rate pieces) | **8.5 s** | 767.5 MB |
| Export, lean (no audio) | 0.7 s | 0.3 MB |
| Import, full | **45.1 s** | |
| Import, lean | 0.7 s | |
| Re-dub after the full import | 168.3 s, **0 lines spoken** | |

The full file is stored, not compressed: WAV barely deflates, and storing it
is what makes the export take seconds. The lean file is the one to send; it
is 1/2,500th of the size. The re-dub after a full import speaks nothing, as
ADR-030 promises. Its 168 s is laying out the two-hour voice track again,
which a `.voxproj` does not carry because it is derived from the lines.

### The OpenAI-compatible route

Through uvicorn on loopback, the same engine behind both routes, warmed
first. Twenty sentences of the same length, a new sentence each time so no
take is reused. The native figure includes fetching the take's audio, so both
columns end with the audio in hand.

| | median | p95 |
|---|---|---|
| Native: `POST /v1/synthesize`, then `GET` the take's audio | 398 ms | 1,221 ms |
| OpenAI: `POST /v1/audio/speech`, `wav` | 410 ms | 744 ms |
| Difference at the median | **+12 ms** | |
| First chunk of a streamed `pcm` response | **245 ms** | 371 ms |

The layer's cost is within the noise of the engine itself. The streamed first
chunk meets spec §9's 400 ms at the p95 as well as the median, through the
whole stack: the OpenAI layer, the gate, synthesis of the first sentence,
watermarking and the response.

## Watermark — M2

Measured on **dev-intel**, on real Piper speech. Scheme `voxforge-ss-v1`,
threshold 0.035. See [ADR-009](decisions/ADR-009-watermarking-scheme.md) for the
threat model these numbers sit inside.

**Audibility**

| Signal | Signal-to-watermark ratio |
|---|---|
| Piper speech | 33 dB |
| Synthetic harmonic stack (the harder case) | 22 dB |

**Detection, marked audio**

| Transformation | Confidence | Detected |
|---|---|---|
| Untouched | +0.084 | ✅ |
| Volume × 0.5 | +0.080 | ✅ |
| Volume × 1.8, clipped | +0.083 | ✅ |
| First 1.5 s only | +0.082 | ✅ |
| Middle 2 s (offset trim) | +0.075 | ✅ |
| Offset by 137 samples | +0.067 | ✅ |
| 16-bit WAV round trip | +0.082 | ✅ |
| Additive noise at −34 dB | +0.032 | ❌ |
| Crude 2× downsample | −0.001 | ❌ |

**False positives, unmarked audio**

| Signal | Confidence | Detected |
|---|---|---|
| Piper speech | −0.002 | ✅ correctly not detected |
| White noise | +0.016 | ✅ |
| 440 Hz tone | −0.023 | ✅ |
| Silence | 0.000 | reported inconclusive |

Worst marked score +0.067 against worst unmarked +0.016: a margin of about 4×,
which is where the 0.035 threshold came from.

**Not measured:** lossy codec round-trips. ffmpeg is not installed on this
machine, so MP3, AAC, and Opus survival is claimed by ADR-009 and unverified.
It becomes measurable in M6, when ffmpeg becomes a dependency, and the claim
should be treated as untested until then.

## Frontend bundle — M1

Measured on **dev-intel**, `vite build`, production mode.

| Asset | Raw | Gzipped |
|---|---|---|
| JavaScript | 370 kB | 120 kB |
| CSS | 27 kB | 5 kB |
| HTML | 0.4 kB | 0.3 kB |
| **Total** | **397 kB** | **125 kB** |

What that buys at M1: React 19, react-router, i18next with three locale
catalogs, fifteen primitives, the shell, and the gallery route.

The gallery is included in production builds (ADR-005) so the accessibility
audit runs against the shipped artifact. It accounts for a meaningful share of
the above; if bundle size becomes a constraint it is the obvious first thing to
split into a lazy chunk.

**No budget is enforced yet.** A limit set before there is a feature workload to
size it against would be arbitrary. M2 is the point to set one, when synthesis
UI shows what a real screen costs.

## Test suite — M1

Measured on **dev-intel**.

| Suite | Count | Wall clock |
|---|---|---|
| Python (pytest) | 594 | ~24 s |
| Web unit (vitest) | 594 | ~9 s |
| Rust (cargo test) | 21 | <1 s |
| End-to-end (Playwright, Chrome) | 49 | ~40 s |
| **Local gate** (`scripts/ci-local.sh`, without e2e) | — | ~90 s |

Counts are current as of M3; the M1 heading is kept because the measurement
method has not changed.

Spec §10 asks for contract tests that run in under five seconds and gate every
commit. The Python suite meets that.

## Build times — M1

Measured on **dev-intel**, warm caches.

| Task | Time |
|---|---|
| `vite build` | ~2 s |
| `cargo build --release` (Tauri, cold) | ~5 min |
| `pnpm tauri build --debug` (bundle + dmg) | ~1 min after a warm Rust cache |

## Disk

Measured on **dev-intel** after M1, with debug and release Rust builds and a
bundled `.app` and `.dmg` present.

| | |
|---|---|
| `target/` | 4.0 GB |
| `node_modules/` | 216 MB |
| `.venv/` | 84 MB |
| **Total in-repo** | **~4.3 GB** |

Playwright browsers are **not** included: none could be installed on this
machine (see below), so the ~500 MB they normally cost is a CI-only expense
here.

**Correction.** M0 and M1 both stated ≥ 60 GB free before M2. That assumed
torch checkpoints. Tier-0 ONNX weights are far smaller — the Piper voice is
63 MB and the engine's own environment about 200 MB — so **M2 needed roughly
2 GB**, not 60. The 60 GB figure stands for M11, when Tier-1 GPU engines arrive.

## Not measured, and why

Honesty about coverage matters more than a full-looking table.

| | |
|---|---|
| Cloning speaker similarity | **Tier 0 does not clone at all** — see the [ADR-004 amendment](decisions/ADR-004-tier0-cpu-engine-tier.md). There is nothing to measure until M11. |
| Naturalness | Piper is a VITS-class model and audibly synthetic. The §1 bar is measured by the M12 eval harness, not asserted before then. |
| Lossy-codec watermark survival on arbitrary audio | AAC 192k through the dub pipeline is measured above. Other codecs and bitrates, and audio not made by the pipeline, are the M12 eval harness's. |
| Word error rate | Needs a labelled fixture set; the M12 eval harness builds one. Word-perfect on our own synthesized speech, which is a far easier case than real recordings. |
| Dictation accuracy over long sessions | Only short sessions have been driven end to end. |
| Diarization outside English | VoxConverse is mostly English broadcast speech. No labelled multi-speaker set in German or Arabic has been measured. |
| Durable-write cost on Linux | macOS `fsync` is not a device flush; the Linux number would be larger and there is no Linux machine here. |
| Job throughput under contention | One worker, one job at a time (ADR-015). Concurrency is M11, and measuring contention that cannot happen yet would be inventing a workload. |
| WebKit rendering and audit | Playwright installs no browser on macOS 12, so the WebKit pass runs only in CI. This machine can prove the audit passes in Chrome and nothing more. |
| Cold start | The shell opens, but there is no meaningful first-run work to time until the model manager lands in M2. |
