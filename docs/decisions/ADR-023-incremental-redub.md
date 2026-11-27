# ADR-023 — Incremental re-dub: a stored graph and a track patched in place

- **Status:** Accepted
- **Date:** 2026-11-27
- **Milestone:** M7
- **Builds on:** [ADR-016](ADR-016-job-store.md), [ADR-022](ADR-022-time-stretch.md), [ADR-009](ADR-009-watermarking-scheme.md)

## Context

Spec §9 sets a target: a one-word edit in a two-hour project, re-dubbed in
five seconds or less. M6's pipeline cannot get near it, for three reasons:

1. **Checkpoints belong to one job** (ADR-016). Changing a line means
   starting a new `dub`, which runs ASR again before anything it could reuse.
2. **The voice track is temporary.** Stage 9 lays it out, encodes it and
   deletes it. Laying it out again takes 4.4 s per ten minutes of programme
   on dev-win, about 53 s for two hours.
3. **Encoding is the slowest step.** Muxing ten minutes takes 13 to 17 s, so
   about 3.5 minutes for two hours. Nothing done to that step gets it under
   five seconds.

## Decision

### What the five seconds measures

**From saving an edit to the patched voice track being playable in the
review screen.** The downloadable file is re-muxed afterwards by a
background `export` job. Its time is measured and reported beside the
headline figure, and the download is marked out of date until it finishes.

### A dependency graph per line, stored

Each segment row stores the address of every artefact it produced. An
address is a hash of that artefact's inputs:

| Artefact | Inputs |
|---|---|
| translation | source text, target language, tone, MT engine and model |
| speech | spoken text, voice, engine, model hash, synthesis settings |
| fit | speech, the shot window, headroom to the next line |
| placement | the schedule over every fit (M6's push-back rule) |

A re-dub works out which addresses an edit changes, and rebuilds an artefact
only if its address changed. A rebuilt artefact that comes out the same stops
the cascade: a re-translation that gives the same sentence synthesizes
nothing. The rules live in one module, `dubbing/graph.py`.

### A persistent track, patched where it changed

- Stage 9 keeps its voice track at `/data/dubs/<dub>/voice.wav`, with a
  placement per line (start frame, length).
- The track is 16-bit mono PCM, so a line's region is a fixed byte range. A
  re-dub opens the file and overwrites only the regions that changed.
- **Crossfade repair.** Each line fades in and out over 10 ms as it is
  written. A rewritten region therefore meets silence or a faded edge, and
  never clicks against its neighbour.
- If a line's new length moves the lines after it, every line whose
  placement changed is rewritten. The cascade stops at the first line with
  slack. A region a line no longer covers is cleared to silence.
- **The watermark is per line**, keyed to the chip phase of the line's start
  frame (M6 snaps lines to the watermark's hop grid). A rewritten line is
  marked exactly as a full build would mark it, and a patched track is held
  to the same detection result as a fresh one.

### Two job kinds

- **`redub`**: plan → translate → synthesize → fit → patch. It reads the
  project from the database, never the source file, so it never runs demux,
  separation or ASR.
- **`export`**: re-muxes the current track over the bed and the source.
- An edit queues a `redub` unless one is already queued for that dub, in
  which case the edit joins it. This coalesces rather than debounces, so no
  edit ever waits on a timer.

## Options rejected

- **Re-running `dub` with a smarter cache.** It still pays for ASR and demux,
  and even with every cache hit the whole track has to be laid out again. It
  misses the target by a factor of ten before encoding starts.
- **Rewriting the whole track per edit, without encoding.** About 53 s for
  two hours. Simple, and ten times too slow.
- **Copy-on-write: a new track file per edit.** No reader ever sees a
  half-written region. But copying 600 MB per edit spends the budget on
  I/O, and Docker Desktop's file sharing makes that worse.
- **An incremental export** (re-encode only the changed AAC frames and
  stream-copy the rest). AAC frames depend on their neighbours through
  priming and overlap, so a gapless splice needs care that the spec does not
  ask for. The stream copy of a two-hour file is also not reliably under five
  seconds. Left for later, and named in the M7 plan's out-of-scope list.

## Consequences

- **A reader can see a half-written region.** In-place writes are not atomic.
  The regions are small, the review screen re-fetches after the `redub`
  finishes, and the export only reads a finished track. Accepted.
- **The engine has to be warm.** A cold Piper load costs 0.6 to 1.3 s and
  fits. An engine container that has to start does not. The benchmark is
  taken with the TTS engine loaded, which is what the review screen does
  while a dub is open, and it says so.
- **The worst case is a long cascade.** A line that grows into a dense passage
  can move many lines. That cost is real, and the benchmark reports the worst
  case it saw next to the median.
- **Projects from M6 have no stored addresses or track.** Their first re-dub
  rebuilds both once, is reported as a full rebuild, and is not counted in
  the benchmark.
