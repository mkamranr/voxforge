# ADR-018 — Machine translation is an engine kind, with the LLM chain on top

- **Status:** Accepted
- **Date:** 2026-08-28
- **Milestone:** M5
- **Builds on:** [ADR-011](ADR-011-engine-process-isolation.md), [ADR-014](ADR-014-cleanup-endpoint.md)

## Context

Spec §8 describes M5's translation step as a "translate/reflect/adapt chain":
translate literally, critique the result, then produce an adapted version the
critique justifies. That is a description of an LLM doing three passes.

Spec §1 says something else:

> *"No account, no API key, no credits, no usage meter for the core workflow."*

Dubbing is a core workflow. If translation requires an LLM endpoint, then the
core workflow requires configuration the spec says it must not, and the claim
on the front of the README stops being true.

ADR-014 already faced the smaller version of this for transcript cleanup and
resolved it by making cleanup optional and off by default. Cleanup could be
optional because transcription is complete without it. **Translation is not
optional to dubbing.** A dub with no translation is not a degraded dub; it is
not a dub. So the ADR-014 shape does not transfer unchanged.

## Decision

**Two things, and the order matters.**

First, `mt` becomes an engine kind alongside `tts` and `asr`. A local
translation model is discovered through the registry, declares a capability
manifest, and runs process-isolated under ADR-011 like every other engine. A
Tier-0 `mt` engine is always available, so **the offline path is complete on
its own**: drop in a video, get a dub, no configuration, no network.

Second, the reflect/adapt chain is an **upgrade layered over that path**, not a
tier of it. When an endpoint is configured under ADR-014's classification and
consent rules, translation runs the three passes and the review UI shows all
three columns. When it is not, the literal pass stands alone.

## Why translation is an engine and not a service module

The alternative was a `translation.py` service calling a library directly,
which is less machinery. It was rejected because a translation model is a
model: it is downloaded, cached, versioned, memory-resident, and it conflicts
with other models' dependency pins exactly as Piper and Whisper did in M2 —
the conflict that forced ADR-011 in the first place.

Giving it a different lifecycle because its output is text rather than audio
would be an accident of return type. The registry, the capability manifest, the
model cache, and the process boundary all apply unchanged, and reusing them
costs less than maintaining a parallel path that does the same four things
slightly differently.

It also settles a question M9 would otherwise reopen: a community translation
plugin is just an `mt` engine, with no new extension point.

## What the manifest has to say

`languages` cannot be `model-dependent` here the way it is for Whisper.
Whisper's fixed answer is "whatever the weights cover" and the orchestrator can
ask the loaded model. Translation is directional — a model covering English and
German may translate one way and not the other — so the manifest declares
**pairs**, and stage 1 of the dub job checks the requested pair against the
installed model before any work starts. A dub failing at the translate stage
for a language pair that was knowable at submission is the failure this
prevents.

## The cost that was accepted

**Two translation paths whose outputs differ in quality.** The same video
dubbed on two machines can differ depending on whether one has an endpoint
configured. That is a real inconsistency and it is accepted, because the
alternative is either a worse offline result for everyone or a core workflow
with a configuration prerequisite.

The review UI must therefore be honest about provenance rather than presenting
all output as equivalent: the critique column reads as *unavailable* when no
endpoint is configured, not as empty. An empty column says the model had no
critique. An unavailable one says the pass did not run. Those are different
claims and the interface should not conflate them.

**A second cost:** the local model's quality sets the floor for the product's
reputation, since it is what most users will see. Choosing it is a Tier-0
engine decision with the same weight as ADR-008's choice of Piper, and it gets
the same treatment — licence verified against the distributed artefact rather
than recalled, and quality measured rather than assumed.

## What this does not change

Nothing about §1's guarantee for audio. Under every configuration in M5,
**audio never leaves the machine.** The optional endpoint receives segment text
and returns segment text, exactly as ADR-014's cleanup endpoint does. After
M5 there are still exactly two paths by which anything leaves this machine,
both text, both opt-in, both classified and consented under ADR-014.
