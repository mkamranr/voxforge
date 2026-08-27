# ADR-012 — faster-whisper as the Tier-0 ASR engine

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M3
- **Builds on:** [ADR-004](ADR-004-tier0-cpu-engine-tier.md), [ADR-011](ADR-011-engine-process-isolation.md)

## Context

Spec §5 puts "one Whisper-family ASR" in Tier 0 and requires it to run on CPU.
ADR-004 additionally rules out PyTorch, because it has no macOS `x86_64` wheels
past 2.2.x.

M2's experience says to check installability before deciding anything, so this
ADR is written against measurements rather than recollection — the same
discipline that caught `piper-tts` being GPL rather than MIT.

## What was measured

On **dev-intel** (Intel i7-6820HQ, macOS 12.7.6, x86_64), Python 3.11:

| Package | macOS x86_64 wheel | Verdict |
|---|---|---|
| `faster-whisper` 1.2.1 | pure Python | ✅ |
| `ctranslate2` 4.8.1 | `macosx_11_0_x86_64` | ✅ installs and runs |
| `pywhispercpp` 1.5.1 | none — sdist only | ❌ would need a compiler |
| `openai-whisper` | none — needs torch | ❌ ruled out by ADR-004 |
| `whisper-cpp-python` | none — sdist only | ❌ |

Warm real-time factors, greedy decoding, discarding a warm-up pass and taking
the best of three:

| Model | Load | RTF | |
|---|---|---|---|
| `tiny.en` | 2.2 s | **0.090** | 11× realtime |
| `base.en` | 1.1 s | **0.168** | 6× realtime |
| `small.en` | — | 0.755 | 1.3× realtime |

Transcription of Piper-generated speech was word-perfect, and **word-level
timestamps work**.

**A measurement note worth keeping.** The first reading was RTF 1.066, which
would have made live dictation look marginal and might have pushed this ADR
toward a smaller model or away from live partials entirely. It was warm-up
contamination: the first decode after loading pays lazy initialisation. The
figures above are steady-state, and the difference between the two is a factor
of twelve.

## Decision

**faster-whisper on CTranslate2**, with **`base` multilingual** as the Tier-0
default download.

- Multilingual, not `base.en`. M5's dubbing pipeline has to transcribe a source
  language that is not English by definition, and an English-only default would
  have to be replaced two milestones later. `tiny.en` and `small` remain
  one-click alternatives for people who want speed or accuracy specifically.
- Word timestamps come with it. Spec §5 assigns those to a Tier-1 engine; Tier 0
  having them means M5 does not need a second ASR to get segment timings.

## Consequences

- **A second inference runtime enters the tree.** CTranslate2 alongside ONNX
  Runtime, each in its own engine environment. This is the first real test of
  whether [ADR-011](ADR-011-engine-process-isolation.md)'s boundary generalises
  rather than merely existing, and it is deliberately being taken now rather
  than in M9 when there would be three.
- `faster-whisper` reads WAV without ffmpeg, which is not installed on this
  machine. M3 therefore adds no system-level dependency. ffmpeg arrives in M5
  for demuxing video, and that is the right milestone to introduce it.
- Whisper hallucinates on silence and on non-speech audio — a well-documented
  behaviour, not a bug in this integration. The transcription service applies a
  voice-activity filter and the docs say plainly that a confident transcript of
  a silent recording is a known failure mode of the model class.
- Licences verified against the distributions before any download code ships:
  `faster-whisper` MIT, `ctranslate2` MIT. Model weights are recorded
  separately in `NOTICE`, per spec §5 — the engine's licence says nothing about
  the weights', which is exactly the trap M2 caught with Piper.
- Revisit if a permissively licensed streaming ASR becomes viable on CPU; spec
  §5 already anticipates one at Tier 1 for dictation.
