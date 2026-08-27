# ADR-014 — Transcript cleanup over an OpenAI-compatible endpoint

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M3

## Context

Spec §8 lists "optional local-LLM cleanup" for M3. The project owner asked for
a rules-based pass **plus** configurable OpenAI-compatible model settings — base
URL, model name, optional API key — and clarified that the server would be vLLM
or Ollama, running on the same machine or the same network.

This is the first feature in VoxForge by which user content can leave the
machine, so it is worth being precise about what §1 actually says:

> *"everything a hosted voice API does, but the audio never leaves the machine
> unless the user explicitly opts in. No account, no API key, no credits, no
> usage meter for the core workflow."*

Two clauses matter. "Unless the user explicitly opts in" permits this. "For the
core workflow" means transcription itself must never require it. Both are
honoured: cleanup is optional, off by default, and transcription is complete
without it.

## What is actually sent

**Transcript text. Never audio.** Under no configuration in M3 does recorded or
uploaded audio leave the machine. This is the load-bearing distinction and it is
stated in the interface, not only here.

## Address classification

An earlier draft of the M3 plan claimed VoxForge "cannot tell these apart: a URL
is a URL". That was wrong, and correcting it produced a better design.

VoxForge cannot verify what software at the far end *does* with a transcript.
It can certainly classify the address it is dialling, and the two are different
claims. Endpoints fall into three tiers:

| Tier | Matches | Treatment |
|---|---|---|
| **This machine** | `127.0.0.0/8`, `::1`, `localhost` | Single confirmation. Nothing leaves the machine. |
| **This network** | RFC 1918, `169.254.0.0/16`, `fc00::/7`, `*.local` | Confirmation, plus a note that plain HTTP on a LAN is readable by anything on that LAN. |
| **Outside** | everything else | A distinctly stronger acknowledgement naming the host. This is the case §1's opt-in clause is about. |

The classifier is a **security control, not a label**, and is treated as one:
it is a pure function, it is fuzzed, and it is written to fail closed. Inputs
specifically covered include `127.0.0.1.evil.example` (a public host whose name
begins with a loopback address), userinfo tricks such as
`http://127.0.0.1@evil.example/`, decimal and octal encodings of addresses,
IPv6 forms including IPv4-mapped addresses, and hostnames that merely *look*
private. Anything it cannot confidently classify is treated as **outside**,
because the failure that matters is calling a public host local.

What it deliberately does **not** do is resolve DNS to check where a hostname
points. That would make classification depend on a network round-trip whose
answer can change between the check and the request — a time-of-check to
time-of-use gap — and it would leak the configured hostname to a resolver
before the user has agreed to anything.

## Making the local path the easy one

The intended configuration is local, so the design defaults to it rather than
offering a generic "call an API" field and hoping:

- Opening the cleanup settings probes `localhost:11434` (Ollama) and
  `localhost:8000` (vLLM) and offers what it finds, reading the model list from
  the endpoint. Configuration becomes a choice from a list.
- **The API key is genuinely optional.** Ollama does not use one; vLLM usually
  does not. The field is not required and not nagged about.

## Guardrails

1. Off by default, and unconfigured by default.
2. Enabling requires acknowledging what is sent and where — the endpoint and
   its tier, in a sentence, not a tooltip.
3. The endpoint and tier are visible wherever cleanup runs.
4. Any API key lives in the OS keychain where one exists, never in the settings
   file, **never in a log line**, and redacted from every error. Spec §7's
   posture applied to a credential this codebase did not previously hold.
5. **Cleanup failure never loses the transcript.** A dead endpoint, a timeout,
   or a malformed response degrades to the raw text. Losing a transcript to an
   optional post-processing step would be an unforgivable trade.
6. Disabled in the offline verification test, which continues to prove every
   core workflow runs with the network cable pulled (spec §9).
7. A bounded timeout and no retries by default. A cleanup step that hangs is
   worse than one that does not run.

## What is not promised

The classification is easy to over-read, so this is explicit:

VoxForge can tell you the address it is dialling and whether that address is
local, private, or public. **It cannot tell you what the program at the other
end does with a transcript once it arrives.** A local endpoint means the bytes
stayed on the machine; it does not mean the software receiving them is
trustworthy, does not log, or does not forward. Running a model locally is a
meaningful privacy property and it is not the same as auditing it.

## Consequences

- The rules-based pass ships first and works with no endpoint configured at
  all, so the useful part of cleanup — filler words, a replacement list for
  names the model mishears — has no privacy question attached.
- A shared `.voxproj` (M8) must never carry a cleanup endpoint or credential.
  Recorded here because that is where the URL would become
  attacker-influenced, and the format is designed later.
- Revisit if a permissively licensed local model becomes small enough to bundle
  without the multi-gigabyte download that made an in-tree LLM a poor trade for
  M3.
