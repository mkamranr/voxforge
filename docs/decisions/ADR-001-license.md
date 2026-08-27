# ADR-001 — Application license

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M0
- **Deciders:** Project owner, lead engineer

## Context

VoxForge must pick a license before the first commit, because the choice is
effectively irreversible once outside contributions arrive. Spec §5 requires the
choice be deliberate and the reasoning written down.

Three properties of this project constrain the answer:

1. **It is local-first.** The core product runs on the user's machine. The
   "network use is not distribution" loophole that motivates AGPL over GPL is
   therefore *not* the main event — but VoxForge explicitly ships a headless
   server mode (`voxforge serve`, spec §3) and an OpenAI-compatible HTTP API.
   Hosted redistribution is a foreseeable outcome, not a hypothetical.
2. **It is dual-use.** Voice cloning carries the impersonation risks §6 is built
   around. A copyleft license does not prevent misuse, but it does keep
   downstream forks — including hosted ones — obliged to publish source, which
   makes the consent and watermarking machinery in §6 auditable rather than
   strippable-in-private.
3. **It aggregates third-party models and engines** under mixed licenses
   (Apache-2.0, MIT, and some non-commercial weights). The app license governs
   our code; model licenses are tracked separately in `NOTICE`.

## Options considered

### A. AGPL-3.0-or-later — *chosen*

Strong copyleft, extended to network interaction (§13). A third party running
VoxForge's server mode as a hosted service must offer source to its users.

- **For:** Closes the SaaS loophole that matters given `voxforge serve` and the
  `/v1/audio/*` surface. Keeps §6's safety machinery visible downstream.
  Precedent in this exact category — the reference product (VoiceStudio /
  OmniVoice-Studio) chose it, so ecosystem expectations already point here.
- **Against:** Many companies ban AGPL dependencies outright, which suppresses
  corporate contribution and embedding. Plugin authors may worry the SDK's
  license reaches their engine code — see "Consequences".

### B. Apache-2.0

Permissive with an express patent grant.

- **For:** Maximum adoption; frictionless embedding; the patent grant is
  genuinely valuable in an ML-adjacent field. Compatible with almost every model
  license we would want to ship.
- **Against:** A hosted competitor could take the whole product closed-source,
  including stripping consent records and watermarking, with no obligation to
  publish. For a tool whose main non-technical selling point is verifiable local
  privacy, that is the wrong default.

### C. Dual license (AGPL-3.0 + commercial exception)

- **For:** Copyleft protection plus a revenue path; standard "open core" posture.
- **Against:** Requires a CLA from every contributor to keep relicensing rights,
  which is real friction and real administration for a project with no legal
  entity behind it yet. Premature.

## Decision

**AGPL-3.0-or-later** for first-party code, i.e. everything in this repository
except `packages/plugin-sdk/`.

`packages/plugin-sdk/` will be **Apache-2.0** when it ships in M9. It is the
interface third parties compile against, and applying network copyleft to an
integration shim would defeat gap G10's purpose — out-of-tree engines that do
not require forking VoxForge. This split is the conventional resolution and is
noted here so M9 does not relitigate it.

## Consequences

- `LICENSE` at the repository root is the canonical AGPL-3.0 text.
- `NOTICE` tracks third-party model and weight licenses separately; the app
  license says nothing about what models a user may legally run.
- Contributions are accepted inbound=outbound (AGPL-3.0-or-later) with no CLA.
  Dual licensing later would require contacting every contributor — accepted as
  the cost of option C's rejection.
- **Non-commercial model weights must never be bundled**, only downloaded after
  the user is shown the terms (spec §5). AGPL on our code does not launder a
  restrictive weight license.
- Revisit if a commercial entity forms around the project, or if AGPL is shown
  to be materially blocking contribution.
