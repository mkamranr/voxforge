# ADR-024 — Direction notes are compiled, not interpreted

- **Status:** Accepted
- **Date:** 2026-11-27
- **Milestone:** M7
- **Builds on:** [ADR-014](ADR-014-cleanup-endpoint.md), [ADR-019](ADR-019-machine-translation-engine.md), [ADR-023](ADR-023-incremental-redub.md)

## Context

Spec §3 (gap G2) asks for per-line direction in plain language, such as "a bit
slower" or "make this urgent", that changes both the translation's register
and the delivery. The engines take numbers, not notes:

- Piper takes `length_scale` and `noise_scale`.
- Stage 8 takes a rate.
- The adapt pass takes a tone.
- Tier-1 engines (M11) will take an `instruct` string.

## Decision

**A note is compiled once into a small, stored structure, and only that
structure reaches the pipeline:**

```
rate          float | null    stage 8's target, inside dubbing.rate's band
length_scale  float | null    Piper synthesis setting
noise_scale   float | null    Piper synthesis setting
tone          str | null      the adapt pass's register (ADR-019)
instruct      str | null      stored for engines whose manifest says instruct
applied       [str]           the words or phrases that took effect
ignored       [str]           the ones that did not
compiler      "rules" | "endpoint"
```

The compiled settings are inputs to the line's addresses (ADR-023). A note
re-dubs its own line and nothing else, and a note that compiles to the same
settings as before re-dubs nothing.

### Two compilers

- **Rules** (`directing/rules.py`), always available. A documented English
  vocabulary: slower, faster, calm, urgent, whisper, soft, loud, sad, excited,
  and intensifiers ("a bit", "much"). It is deterministic and offline, and it
  reports every word it did not use.
- **Endpoint** (`directing/endpoint.py`), used only when ADR-014's endpoint is
  enabled and acknowledged. It asks for the structure above as JSON,
  validates it and clamps every number to the rules' range. **Any failure
  falls back to the rules**: bad JSON, a timeout, or a refusal. Results are
  cached by note text and target language, so the same note is never sent
  twice, and re-dubbing a line does not change its delivery.

### What each output does with a Tier-0 voice

| Output | Effect | Needs |
|---|---|---|
| rate | the line's fit target | nothing |
| length_scale, noise_scale | how Piper speaks the line | nothing |
| tone | the register of the adapted translation | the endpoint (the adapt pass is an LLM) |
| instruct | **nothing yet** | an `instruct`-capable engine, M11 |

The review screen shows which of these took effect for each line. A note that
only produced `instruct` says so, rather than appearing to have been ignored.

## Options rejected

- **Sending the note to the TTS as text.** No Tier-0 engine accepts it.
- **Interpreting the note on every render.** An LLM in the render path makes
  the output depend on a remote model that may answer differently each time,
  puts a network call inside the five-second budget, and breaks content
  addressing, because the same input would no longer give the same audio.
- **Rules only.** Fully offline, but limited to a word list, in English. The
  endpoint is already the documented way the product reaches an LLM
  (ADR-014), and it costs nothing when it is not configured.
- **Endpoint only.** It would leave the offline product with no direction at
  all, against spec §1.

## Consequences

- Offline direction is English-only and coarse. A note in another language
  compiles to nothing, and the screen says so.
- `instruct` is collected before anything can use it. That is deliberate:
  M11's engines then apply notes that already exist, rather than asking users
  to write them again.
- The endpoint compiler sends the note text, and nothing else, to whatever
  endpoint the user configured. ADR-014's acknowledgement already covers
  sending transcript text there, and a note is less sensitive than a
  transcript.
