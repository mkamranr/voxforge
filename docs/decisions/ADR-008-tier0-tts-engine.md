# ADR-008 — Piper as the Tier-0 TTS engine

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M2
- **Builds on:** [ADR-004](ADR-004-tier0-cpu-engine-tier.md)

## Context

ADR-004 established that Tier 0 is an ONNX/GGUF CPU tier. This picks the
engine, and does so against measurements taken on the development machine
rather than against recollection — three of the assumptions this ADR started
from turned out to be wrong, and only running the thing revealed it.

Requirements from ADR-004: ONNX Runtime or a GGUF runtime, no PyTorch,
installable on `darwin-x86_64`, permissive weights, inside the 8 GB budget of
spec §9.

## What was measured

On **dev-intel** (Intel i7-6820HQ, macOS 12.7.6, x86_64), `piper-tts` 1.7.0
with `en_US-lessac-medium`:

| | |
|---|---|
| Model load | 1.85 s |
| Synthesis of an 85-character sentence | 1.59 s |
| Audio produced | 5.36 s at 22 050 Hz mono |
| **Real-time factor** | **0.297** — roughly 3.4× faster than realtime |
| Voice on disk | 60 MB |

This is the first genuine performance number the project has. It says the
Tier-0 path is comfortably usable on a ten-year-old CPU, which is what the G7
tier exists to prove.

## What the checks corrected

1. **`piper-tts` is GPL-3.0-or-later, not MIT.** Compatible with our
   AGPL-3.0-or-later application, so it is usable — but it is copyleft, it
   belongs in `NOTICE`, and it is a reason the Apache-2.0 plugin SDK must never
   link it.
2. **Current ONNX Runtime does not support this machine.** Version 1.29 ships
   no macOS `x86_64` wheel at all; 1.23 ships one tagged `macosx_13_0`, which
   needs macOS 13. The newest that installs on macOS 12 is **1.16.3**, and its
   wheels stop at **CPython 3.11**.
3. **onnxruntime 1.16.3 predates NumPy 2** and raises a `SystemError` on import
   against it. Clean with NumPy 1.26.

Point 2 is the consequential one. ADR-004's premise — "runs anywhere, including
x86 macOS" — is true only with an old runtime on an old interpreter. See
[the ADR-003 amendment](ADR-003-python-env-strategy.md#amendment-m2--python-311-not-312).

## Options considered

### A. Piper — *chosen*

- **For:** Measured working on the exact machine ADR-004 was written about.
  Genuinely multilingual, which M5's dubbing pipeline needs and an
  English-first model would not give. Voices are ~60 MB, so first run is a
  short download rather than a multi-gigabyte one. Mature, widely deployed, and
  its ONNX graphs use old opsets — which is why they run on a 2023 runtime.
- **Against:** **Audibly synthetic.** It is a VITS-class model and sounds like
  one next to a modern diffusion or LLM-based TTS. Good enough to build and
  test the entire pipeline against; **not** good enough for spec §1's
  "professionally dubbed" bar. GPL-3.0. Fixed speakers, no cloning — which is
  the tier-wide constraint, not Piper's alone.

### B. Kokoro

- **For:** Materially better sounding at 82M parameters, Apache-2.0.
- **Against:** Fewer languages, ~330 MB, and newer ONNX opsets that a 1.16.3
  runtime may not support — untested, and testing it requires the same old
  runtime this machine is stuck with. Becomes the **Tier-1 one-click upgrade**
  for English quality, where a newer runtime can be assumed.

### C. eSpeak-NG only

- **For:** Tiny, runs anywhere, no ONNX at all.
- **Against:** Formant synthesis. Intelligible, not listenable. Useful as a
  last-resort fallback and as a phonemiser, not as Tier 0.

## Decision

**Piper is Tier 0.** Kokoro is the Tier-1 one-click quality upgrade.

## Consequences

- `NOTICE` records piper-tts as GPL-3.0-or-later, and each downloaded voice
  under its own licence — Piper voices vary by training corpus, and each is
  checked at download time rather than assumed.
- The engine runs in its own subprocess ([ADR-011](ADR-011-engine-process-isolation.md)),
  which also keeps its GPL dependency at arm's length from the rest of the tree.
- **The README must not imply Tier 0 meets the §1 cloning or naturalness bars.**
  It meets neither. The M10 eval harness produces the number; until then there
  is no claim to make.
- Piper's `synthesize()` returns one chunk for a whole utterance, so
  sentence-level streaming is our sentence splitting, not the engine's. Noted
  because it sets what "first chunk latency" can mean in M2.
- Revisit when a permissively licensed, better-sounding CPU model exists, or
  when the macOS 12 constraint stops mattering and a newer runtime unlocks
  Kokoro as the default.
