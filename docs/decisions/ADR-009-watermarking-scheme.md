# ADR-009 — In-house spread-spectrum watermarking

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M2

## Context

Spec §6.2 requires an inaudible, robust watermark in **all** generated audio, on
by default, naming AudioSeal "or equivalent". §6.3 requires a detector shipped
in-app. This is listed as non-negotiable, so the question is not whether but
which.

Two constraints rule out the obvious answer:

- **AudioSeal requires PyTorch**, which has no macOS `x86_64` wheels past 2.2.x
  ([ADR-004](ADR-004-tier0-cpu-engine-tier.md)). It cannot run on the machine
  this project is developed on, nor on the G7 tier generally.
- **Its weights are non-commercially licensed**, which sits badly in an
  AGPL-3.0 application and cannot be bundled per spec §5.

## Options considered

### A. In-house spread-spectrum watermark — *chosen*

A pseudorandom sequence, keyed and shaped to the signal, embedded across
frequency bands in the STFT domain and recovered by correlation. NumPy and
SciPy only.

- **For:** Runs on every platform including this one. No licence encumbrance,
  no model to download, nothing to bundle. Small enough to be read and audited
  in one sitting, which matters for a security-adjacent feature. The detector
  is the same code path in reverse, so §6.3 comes almost free.
- **Against:** **Materially weaker than a learned watermark.** See the threat
  model below. It is a genuine capability gap, not a rounding error.

### B. AudioSeal where PyTorch exists, in-house elsewhere

- **For:** Best available robustness per platform.
- **Against:** Two implementations to maintain and two detectors to keep in
  agreement; a capability that silently varies by platform; and non-commercial
  weights entering a supported path, which needs its own licence decision. The
  complexity is real and the benefit accrues only to users who already have the
  strong path.

### C. AudioSeal only, refusing to generate without it

- **Against:** The strictest reading of §6, and it makes the application
  unusable on every Intel Mac and older Linux box — the exact tier G7 exists to
  serve. Rejected.

## Decision

**An in-house spread-spectrum watermark**, on by default, with the detector
shipped in-app and in the CLI.

## Threat model — what this does and does not survive

Stated explicitly, because a watermark whose limits are not written down will
be assumed to have none.

**Expected to survive:**

- Volume scaling and normalisation
- Lossy re-encoding at reasonable bitrates (MP3, AAC, Opus at 96 kbps+)
- Resampling between common rates
- Mono/stereo conversion
- Trimming, provided a few seconds of marked audio remain

**Expected to fail:**

- Aggressive time-stretching or pitch shifting
- Heavy noise addition or aggressive denoising
- Very low bitrate encoding
- Deliberate, informed removal by someone who has read this file — the scheme
  is public and unkeyed detection is straightforward

**Explicitly not claimed:** this is not a forensic-grade or adversarially robust
watermark. It answers "did VoxForge probably generate this?" honestly and
usefully. It does not answer "can this be proven in a dispute against a
motivated adversary?" Anyone needing the second thing needs a different tool,
and the documentation says so rather than letting the presence of a watermark
imply more than it delivers.

**Robustness is measured, not asserted.** The M2 verification runs marked audio
through each transformation above and records the detection rate in
`docs/benchmarks.md`, alongside the false-positive rate on unmarked audio.

## Consequences

- The provenance manifest (§6.4) records the **scheme name and version**, so
  audio marked by a future stronger scheme is distinguishable from this one
  rather than silently conflated.
- The detector reports a **confidence**, not a boolean. A correlation score with
  a stated threshold is honest; "yes/no" implies a certainty the method does not
  have.
- Watermarking is enforced as an **invariant** in the synthesis path, not as a
  step a caller can forget: audio leaves the pipeline marked, or the override is
  recorded in the database with a timestamp.
- Disabling requires explicit confirmation, is logged, and is unavailable in
  headless mode without a flag (§6.2).
- Revisit when a permissively licensed, CPU-runnable learned watermark exists.
  The manifest's scheme field is what makes that migration legible.
