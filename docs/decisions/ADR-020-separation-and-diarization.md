# ADR-020 — Demucs for separation, and why diarization waits

- **Status:** Accepted
- **Date:** 2026-08-28
- **Milestone:** M6
- **Builds on:** [ADR-004](ADR-004-tier0-cpu-engine-tier.md), [ADR-011](ADR-011-engine-process-isolation.md)

## Context

Spec §8 lists both **separate** and **diarize** as stages of M6's pipeline.
They look like a pair — two preprocessing steps that run before transcription —
and it would be reasonable to expect them to ship together. They do not, and
the reason is not effort.

## Decision

**Separation ships in M6. Diarization does not.**

Separation is a Tier-0 `separator` engine running Demucs. Diarization is
deferred to M7, where the directorial layer needs per-segment speaker identity
anyway and can absorb the work with a use for its output.

## Why separation is not optional

Spec §3 asks for "background preservation": separate stems, dub the voice stem
only, remix with the original bed at the original level, expose a wet/dry
control.

Without separation there is no bed to remix, and the dubbed voice replaces the
entire soundtrack — music, ambience, effects and all. The output stops sounding
like the original film and starts sounding like a voiceover recorded over
silence. Every other quality decision in this milestone is inaudible next to
that one, so separation is in the default path rather than behind a flag.

Demucs is MIT, runs on CPU, needs no account, and is the strongest
freely-licensed option. It matches ADR-004's Tier-0 constraint and ADR-011's
process isolation without an exception.

**It is also slow on CPU, and that is the milestone's main performance risk.**
The M6 plan schedules a timing spike before anything is built on top of it,
because the §2 north star — a 10-minute video dubbed in under 10 minutes of
wall clock — has to hold with separation inside it. If the measurement says it
cannot, this ADR is amended in place with the number that disproved it, and
separation becomes opt-in with the consequence spelled out in the interface.

## Why diarization does not ship

The standard tool is pyannote. Its code is MIT. **Its pretrained weights are
gated**: using them requires a Hugging Face account, accepting terms on each
model's page, and passing an access token at load time.

Spec §1 promises "no account, no API key" for the core workflow. Multi-speaker
dubbing is core, not an extra. Shipping it on gated weights would mean the
first thing a user does with VoxForge's headline feature is create an account
with a third party and accept someone else's terms — which is the precise
experience §1 exists to rule out. The engine manifest even has a `gated:` field
for declaring this, and a Tier-0 engine that had to declare `gated: true` would
be a contradiction in terms.

### The alternatives, and what each costs

**sherpa-onnx speaker diarization.** Non-gated, ONNX, CPU-capable — it clears
the licence bar cleanly. It is a segmentation-plus-embedding pipeline whose
accuracy on overlapping speech is materially below pyannote's, and it needs its
own clustering and speaker-count heuristics on top. That is a research task
with an uncertain answer, not an integration task.

**Embeddings plus clustering, built here.** Fully under our control and no new
licence question. It is also the largest of the three options: an embedding
model, a clustering strategy, a speaker-count estimator, and a tuning loop
against real material — a milestone's work on its own, and it would not beat
sherpa-onnx on the first attempt.

**Do it later, deliberately.** Chosen. M7 introduces the directorial layer,
which is per-segment and speaker-aware by nature. Diarization lands there with
a consumer for its output and a milestone's attention, rather than as the fifth
new thing in a milestone that already introduces ffmpeg, an MT engine, a
separator, and a nine-stage pipeline.

## The cost that was accepted

**Every speaker in the source becomes one voice in the dub.**

For a single-narrator video — a lecture, a tutorial, a documentary voiceover —
this is the correct output and the limitation is invisible. For anything with a
conversation in it, the dub is wrong in a way no one will need to be told
about. It will be the first issue filed against M6.

Two things follow from accepting that, and both are requirements rather than
nice-to-haves:

1. **The UI says it before the render, not after.** A user who learns this from
   the output has been wasted; one who learns it from the setup screen has been
   informed. It belongs where the target voice is chosen.
2. **Segments carry a speaker field from the start**, populated with a single
   constant in M6. Adding the column in M7 would mean migrating every project
   that already exists, and the schema cost of an unused field now is one
   column.

---

## Amendment (M6) — separation is opt-in, and the north star excludes it

- **Date:** 2026-08-28
- **Status:** Accepted, corrects "Why separation is not optional" above

The section above put separation in the default path and said the timing risk
would be measured before anything was built on it. It has been measured, and
the measurement contradicts the decision.

On **dev-intel**, against a 600 s fixture:

| Model | Structure | Wall | RTF |
|---|---|---|---|
| `htdemucs` | bag of 1 | 831 s | **1.39** |
| `mdx_extra_q` | bag of 4 | 1563 s | **2.60** |

**Separation alone costs 13.9 minutes for a 10-minute video**, against a §2
north star of 10 minutes for the entire dub. It does not fit, and no
configuration of the stage makes it fit: even a single-model variant twice
`htdemucs`'s speed would still spend 7 of the 10 minutes before ASR,
translation, synthesis, or mux had run.

**Separation therefore becomes opt-in**, exactly as this ADR pre-committed. The
default dub path does not separate. A user who wants the original bed preserved
enables it and is told, before the render rather than after, what it will cost
in time.

### Two things this amendment gets wrong to assume

**The quantised model was expected to be faster. It is 1.9× slower.**
Quantisation shrinks a model on disk without reducing its compute, and
`mdx_extra` is an ensemble whose four members each run a full pass. This was
assumed rather than checked, and checking it reversed the conclusion — which is
the argument for the spike having happened before stage 3 was built, not after.

**dev-intel is the slowest target in the matrix**, a ten-year-old CPU with
neither MPS nor CUDA. 1.39 is close to a worst case, not a typical one. That is
why separation is made opt-in rather than dropped: on Apple Silicon or a CUDA
box it may well fit inside the budget, and the right shape is a stage the user
can switch on, with a measured estimate beside it, rather than a capability
removed for everyone on the evidence of one slow machine. The figures for those
platforms are **unmeasured**, and `benchmarks.md` says so.

### What this costs

The §3 promise of background preservation is now something the user opts into
rather than something the pipeline does. A default dub replaces the original
music and effects with silence under the dubbed voice — the outcome the
"Why separation is not optional" section above argued against, now accepted
because the alternative is a default path that misses the north star by 39%.

The wet/dry control still exists; it is simply inert until separation is on.

### Packaging constraints the spike found

Four things the `separator` engine's lockfile has to encode. Recorded here
because each cost time to discover and none is visible from the package index.

- **`demucs==4.0.1`, not 4.1.0.** 4.1.0 adds a dependency on `sphn`, which
  publishes no macOS x86_64 wheel and requires a Rust toolchain to build from
  source. 4.0.1 has no such dependency.
- **`torch==2.2.2` is the ceiling on macOS x86_64.** Later releases publish no
  wheels for that platform. ADR-011's per-engine environments are what make
  this survivable — the pin lands on the separator alone.
- **`numpy<2`, for the same reason ADR-003 already records for Piper.** torch
  2.2.2 is built against numpy 1.x, and a fresh resolve picks numpy 2.x, which
  fails at import with `_ARRAY_API not found`. Demucs then runs, badly, without
  telling you why.
- **Quantised models need `diffq`**, which is a C extension with no wheel and
  therefore a working compiler toolchain. Given the amendment above, no
  quantised model is used, so this dependency stays out.

## Amendment (M6, after ADR-018) — opt-in at the stack level too

- **Date:** 2026-11-26
- **Status:** Accepted, extends the amendment above

The amendment above made separation opt-in per dub. With Docker as the runtime
there is a second cost to leave out of the default: the engine's image carries
PyTorch, about a gigabyte, built for a stage most dubs skip.

- `engine-demucs` sits in a compose profile named `separation`. A plain
  `docker compose up` neither builds nor starts it, and no service depends on
  it. `tests/unit/test_compose.py` holds both in place.
- A dub that asks to separate is checked at stage 1: is the model installed,
  and does the engine answer a ping? If not, the dub is refused in the first
  second with the command that fixes it. Without the check it would run
  demux and wait on a connection at stage 3.
- Stage 3 extracts the source again at 44.1 kHz stereo for the model, because
  stage 2's 16 kHz mono copy would ruin the bed. It then resamples the vocals
  stem to 16 kHz for ASR. Stems are kept in scratch that is addressed by
  content, so dubbing the same file into a second language separates once.
- The engine is locked for Linux only, with CPU builds of torch 2.11. The
  measurement above used torch 2.2.2 on macOS, so the RTF has not been
  re-measured on the Linux image. It is expected to be no worse, but that is
  not a measurement.

## Amendment (M7) — diarization gets its own milestone

- **Date:** 2026-11-27
- **Status:** Accepted, replaces "Do it later, deliberately" above

The decision above deferred diarization to M7, on the grounds that the
directorial layer would need speaker identity and could absorb the work. When
M7 was planned, that turned out to be two pieces of work, and only one of them
belongs to the directorial layer:

- **Assigning a voice to a speaker, and fixing a line's speaker by hand.**
  This is what direction needs, and it is what a user does when an automatic
  label is wrong. **M7 ships it**:
  - a `dub_speaker` table;
  - a speaker column in the review screen;
  - a re-dub of exactly that speaker's lines when their voice changes.
- **Finding the speakers automatically.** This is the research task the
  section above describes: sherpa-onnx, non-gated, with clustering and
  speaker-count heuristics to tune against real material. It shares nothing
  with incremental re-dub except the column it writes.

Putting both in M7 would have made the milestone's headline, a benchmarked
five-second re-dub, depend on a tuning loop with an uncertain end. **Automatic
diarization is therefore M8**, and long-form, interop, extensibility and
hardening move down by one to M9–M12.

The choice of sherpa-onnx over pyannote's gated weights stands. Until M8,
ingest still labels every line `speaker-1`, and the dub setup screen still
says before the render that every speaker gets one voice unless they are
relabelled.

## Amendment (M8) — diarization shipped

- **Date:** 2026-12-07
- **Status:** Accepted, closes "The cost that was accepted" above

[ADR-025](ADR-025-diarization.md) records the engine, the models and the
measurements. In short: sherpa-onnx, non-gated as this ADR required, at 2.9%
DER on the tuning set. A dub detects its speakers by default and labels lines
`speaker-1…N` by first appearance.

The cost accepted above, "every speaker in the source becomes one voice in
the dub", is no longer the default. It remains available as a choice: a dub
asked to be one speaker skips detection and gives exactly M7's output. The
setup warning this ADR required is replaced by what was found, and the review
screen asks the editor to listen to each speaker and merge any that are the
same person.

Separation stays opt-in. When it is on, diarization runs on the vocals stem,
where music cannot be mistaken for a speaker.
