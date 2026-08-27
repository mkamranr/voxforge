# ADR-004 — Tier 0 is the ONNX/GGUF CPU tier

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M0 (decision) — implemented M2/M3
- **Supersedes:** the Tier-0 definition in spec §5

## Context

Spec §5 defines Tier 0 as *"one high-quality multilingual cloning TTS
(Apache-2.0 or MIT weights) and one Whisper-family ASR"*, adding that the tier
"must run on CPU". Separately, gap **G7** asks for an "ONNX/GGUF CPU-only engine
tier that runs anywhere" as a *degradation* path for Intel Mac and older Linux.

Read together, those imply a torch-based cloning model as the default, with ONNX
as a fallback for weak hardware. Measurements on the development machine make
that ordering unworkable:

| Fact | Source |
|---|---|
| CPU is Intel i7-6820HQ (x86_64), GPUs are Intel HD 530 + Radeon Pro 455 | `sysctl`, `system_profiler` |
| No CUDA. No MPS — PyTorch's MPS backend requires Apple Silicon | platform |
| macOS 12.7.6 | `sw_vers` |
| **PyTorch stopped publishing macOS `x86_64` wheels after the 2.2.x series** | PyTorch release policy |

The last item is decisive. It is not that torch engines would be *slow* here —
it is that `pip install torch` has no installation candidate on this platform at
any recent version. A torch-based Tier 0 would be **unrunnable on the machine it
is being developed on**, reducing local development to mocks and pushing every
real synthesis to CI.

This also collides with spec rule 8: *"Assume the user has no GPU until proven
otherwise. CPU must be a first-class, tested path."* A tier that cannot be
executed by the developer is not a tested path.

## Decision

**Tier 0 is the ONNX Runtime / GGUF CPU tier.** G7 is promoted from fallback to
default. Concretely, M2/M3 select Tier-0 engines subject to these hard
constraints, with the specific engines chosen in a follow-up ADR once
benchmarked:

- Inference via **ONNX Runtime** (CPU execution provider) or a **GGUF/`.cpp`**
  runtime — no PyTorch dependency in Tier 0.
- Installs and runs on `darwin-x86_64`, `darwin-arm64`, `linux-x86_64`
  (glibc 2.31+), and `windows-x86_64`.
- Permissive weights (Apache-2.0 / MIT / CC0), bundleable or first-run
  downloadable, recorded in `NOTICE`.
- Runs within the 8 GB RAM budget of spec §9.

Torch-based engines move to **Tier 1** (one-click install), where the existing
capability-manifest machinery already gates them: a manifest declaring
`devices: [cuda]` and `platforms: [linux-x86_64, darwin-arm64]` causes the
orchestrator to refuse the job with an actionable error naming an engine that
can do it (spec §5). No new mechanism is needed to express this.

## Consequences

- **The §1 cloning quality bar is at risk and will be measured, not asserted.**
  A permissively-licensed ONNX cloning TTS is unlikely to reach "a casual
  listener cannot distinguish it from the reference speaker" from a 10-second
  clip. This is the real cost of the decision and it is accepted deliberately.
  The M10 eval harness (G5) reports speaker-similarity cosine for Tier 0 and
  Tier 1 side by side, and `docs/benchmarks.md` publishes both. **The README
  must not claim the cloning bar is met by Tier 0 unless the number says so.**
- The §1 latency bars (≤5 s on Apple Silicon, ≤3 s on mid-range CUDA) **cannot
  be measured on this hardware at all.** Spec §11 requires every performance
  claim to name the hardware it was measured on; until Apple Silicon or CUDA
  hardware is available, those two numbers stay unpublished rather than
  estimated. What this machine can produce is an honest x86 CPU number.
- G7 needs rewording, not new work: "graceful degradation" is now the default
  path, and the *fast* path is the one that degrades gracefully by being absent.
- Positive side effect: the offline integration test and the CI pipeline test
  (spec §10) can run on free CPU runners across all four matrix targets, because
  the default engines have no GPU dependency.
- Revisit when Apple Silicon or a CUDA box joins the project, or if a permissive
  ONNX cloning model closes the quality gap. Either way, Tier 0 stays CPU-only —
  the change would be promoting a *better* CPU engine, not reintroducing torch
  as the default.


---

## Amendment (M2) — Tier 0 does not clone at all

- **Date:** 2026-08-27
- **Status:** Accepted, corrects the "Consequences" section above

The original text said Tier-0 cloning fidelity would be "below the §1 quality
bar" and that the M10 eval harness would measure it. That was too soft, and the
softness mattered: it left the impression that Tier 0 clones badly.

**It does not clone.** Every permissively licensed ONNX TTS engine that runs on
CPU — Piper and Kokoro included — is **fixed-speaker**. There is no reference
clip input. Zero-shot cloning from a 10-second sample requires a speaker-encoder
architecture, and every current one of those is PyTorch, GPU-oriented, or
non-commercially licensed, which is precisely the set ADR-004 ruled out.

**Consequence.** VoxForge cannot clone a voice until the Tier-1 GPU engine
arrives in M9. That is seven milestones during which the headline capability in
spec §1 is absent rather than merely weaker.

**What a voice profile means until then:** a chosen voice, saved delivery
settings, and a consent record. The §6 consent machinery attaches to that object
unchanged, and M9 adds a cloned voice as a fourth kind of source rather than
reshaping the data model.

**What must not happen:** the README, the roadmap, or any UI copy implying
cloning works before it does. This amendment exists so the correction is on the
record rather than absorbed by a quiet edit to the paragraph above.
