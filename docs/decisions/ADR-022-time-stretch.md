# ADR-022 — Dubbed lines are fitted with ffmpeg's `atempo`, then watermarked

- **Status:** Accepted
- **Date:** 2026-11-26
- **Milestone:** M6
- **Builds on:** [ADR-009](ADR-009-watermarking-scheme.md), [ADR-021](ADR-021-ffmpeg-acquisition.md)

## Context

Stage 8 of a dub has to make a translated line fit the shot it belongs to.
`dubbing/rate.py` already decides *how much*: compress up to 15%, then borrow
the silence before the next line, then report an overflow for a human to fix.
What was left open was *how*, meaning which algorithm changes a line's
duration without changing its pitch.

That has two constraints. It has to be good enough on speech at speeds up to
1.15, and it has to ship under a licence compatible with the application's
AGPL-3.0 (ADR-001), inside the api image that already carries ffmpeg.

## Decision

**ffmpeg's `atempo` filter, run by the api container's ffmpeg, one call per
line.** Each line is also resampled to 44.1 kHz mono in the same call, the rate
the mix and the bed use. A line that already fits is only resampled, never
filtered.

## Options considered

- **`atempo`.** A WSOLA-style time-scale modification, part of every LGPL ffmpeg
  build, so it adds no binary and no licence. It is clean on speech below about
  1.25, which is above our 1.15 ceiling. It is weaker on music, which never
  passes through it: only the voice is stretched, never the bed.
- **`rubberband` (librubberband).** Better quality on large ratios. It is
  GPL-2.0-or-later, so ffmpeg is built without it in an LGPL build, and
  enabling it would turn the whole binary into GPL, which ADR-021 rules out.
- **Resampling alone** (playing faster). It raises the pitch with the speed,
  which at 15% is an audible chipmunk effect. Rejected.
- **Our own WSOLA in numpy.** No new dependency, but it is a reimplementation of
  something ffmpeg already does well, and one more piece of signal processing to
  maintain and test. Rejected.

## Watermarking happens after fitting

ADR-009 lists "aggressive time-stretching" among the things expected to defeat
the watermark. So pieces are **not** marked when stage 7 renders them. Stage 9
marks the finished voice track once, after every line has been fitted and
placed. That is the only order in which the audio that leaves the pipeline is
the audio that was marked. It also means the mark is embedded once, not once
per line and again on the track.

Unmarked pieces never leave the pipeline. They live in the dub's scratch
directory, as the synthesize job's sentences already do (ADR-016).

## Consequences

- No new dependency, binary or licence.
- 1.15 remains a figure from the literature rather than one measured on our
  voices. The M6 plan's risk 3 still stands until the eval harness (M11)
  measures it.
- Per-line ffmpeg calls cost a process start each: about 30 ms, against
  seconds of synthesis per line. Batching them into one filter graph is
  possible later and is not worth the complexity now.
