# ADR-019 — Demucs for separation, and why diarization waits

- **Status:** Accepted
- **Date:** 2026-08-28
- **Milestone:** M5
- **Builds on:** [ADR-004](ADR-004-tier0-cpu-engine-tier.md), [ADR-011](ADR-011-engine-process-isolation.md)

## Context

Spec §8 lists both **separate** and **diarize** as stages of M5's pipeline.
They look like a pair — two preprocessing steps that run before transcription —
and it would be reasonable to expect them to ship together. They do not, and
the reason is not effort.

## Decision

**Separation ships in M5. Diarization does not.**

Separation is a Tier-0 `separator` engine running Demucs. Diarization is
deferred to M6, where the directorial layer needs per-segment speaker identity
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
The M5 plan schedules a timing spike before anything is built on top of it,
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

**Do it later, deliberately.** Chosen. M6 introduces the directorial layer,
which is per-segment and speaker-aware by nature. Diarization lands there with
a consumer for its output and a milestone's attention, rather than as the fifth
new thing in a milestone that already introduces ffmpeg, an MT engine, a
separator, and a nine-stage pipeline.

## The cost that was accepted

**Every speaker in the source becomes one voice in the dub.**

For a single-narrator video — a lecture, a tutorial, a documentary voiceover —
this is the correct output and the limitation is invisible. For anything with a
conversation in it, the dub is wrong in a way no one will need to be told
about. It will be the first issue filed against M5.

Two things follow from accepting that, and both are requirements rather than
nice-to-haves:

1. **The UI says it before the render, not after.** A user who learns this from
   the output has been wasted; one who learns it from the setup screen has been
   informed. It belongs where the target voice is chosen.
2. **Segments carry a speaker field from the start**, populated with a single
   constant in M5. Adding the column in M6 would mean migrating every project
   that already exists, and the schema cost of an unused field now is one
   column.
