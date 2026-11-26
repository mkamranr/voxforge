# ADR-011 — Engines run in subprocesses

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M2

## Context

Spec §4: *"each heavy engine runs in a subprocess with its own dependency set,
talking over a small JSON-RPC-ish protocol. A crashing engine must not take down
the backend."*

Two forces make this M2 work rather than later work:

1. **Dependency conflict is not hypothetical.** Tier 0 already pins
   `onnxruntime==1.16.3` and `numpy<2` on Intel macs
   ([ADR-003 amendment](ADR-003-python-env-strategy.md#amendment-m2--python-311-not-312)).
   A Tier-1 torch engine will want NumPy 2. Those cannot share an interpreter,
   so the isolation boundary is the only thing that lets both exist.
2. **The boundary is cheap to build around one engine and expensive to retrofit
   around three.** Every direct call into engine code written before it exists
   is a call that has to be unpicked afterwards.

There is also unfinished business: M0 recorded that shutdown kills only the
direct child, and noted this must become a process-group kill "from M2, when
engines run in their own subprocesses". That is now.

## Decision

Each engine runs as a **child process with its own virtual environment**,
speaking newline-delimited JSON over stdin and stdout.

- **Newline-delimited JSON, not a framework.** The protocol has about six
  methods. Bringing in gRPC or a full JSON-RPC library would add a dependency
  and a schema compiler to carry six messages, and would make the wire format
  harder to inspect when an engine misbehaves — which is exactly when it needs
  to be readable.
- **Binary audio goes over a side channel**, not base64 in JSON. Encoding a
  megabyte of PCM into a JSON string costs a third more bytes and a copy in each
  direction; the engine writes to a file the supervisor names, and the message
  carries the path.
- **stderr is captured and surfaced**, not discarded. An engine that fails
  during model load fails there, and a supervisor that swallows it turns a
  clear error into a timeout.
- **The supervisor owns the lifecycle**: spawn on first use, health-check,
  restart on crash with a bounded retry, idle timeout unload (spec §9 requires
  models to unload after a configurable idle period).

## Consequences

- **Shutdown becomes a process-group kill.** Engine children have children of
  their own, and killing only the direct child leaves them running — the same
  class of bug M0 found with `uv run`, one level deeper. The M0 parent-death
  pipe extends to engines: each engine holds a pipe from the supervisor and
  exits on EOF, so the guarantee survives a signal that runs no cleanup.
- A crashing engine is a reported error with the engine's stderr attached, not
  a 500 from a dead backend. There is an integration test that kills an engine
  mid-synthesis and asserts exactly that.
- Per-engine virtual environments cost disk — roughly 100–200 MB each. Reported
  in the model-manager's disk view alongside weights, because a user asking
  "why is this 2 GB?" deserves the whole answer.
- Cold start pays a process spawn plus model load. Measured: 1.85 s to load the
  Tier-0 voice on dev-intel. Mitigated by keeping the process warm between
  requests and unloading only on idle timeout.
- This is the largest new surface in M2 and the most likely source of
  flakiness. Named as a risk in the plan rather than discovered later.

## Amendment (M5) — the boundary becomes a container

- **Date:** 2026-11-26
- **Status:** Accepted. See [ADR-018](ADR-018-containerised-runtime.md)

In the deployed runtime each engine is a container, not a host subprocess with
a host virtualenv. The decision above is otherwise intact, deliberately:

- **The protocol and the engine packages did not change.** A stdlib-only
  gateway in each engine image spawns the unchanged engine module once per
  connection and bridges the socket to its stdin and stdout.
- **Crash reporting survives the hop.** The engine's stderr and exit code
  travel back on the same socket behind control-character prefixes, so "exited
  with code 3" still arrives with the engine's last words attached. The
  supervisor test suite runs in full over both transports to prove it.
- **The parent-death pipe becomes connection-death.** The gateway kills its
  engine when the connection closes, whether that was a clean shutdown, a
  SIGKILLed backend, or a dropped network.
- **Process-group kills become unnecessary** for engines: `init: true` gives
  each container a PID 1 that reaps and forwards signals.

The cost recorded above, "per-engine virtual environments cost disk", becomes
per-engine images sharing a base layer. Their size is not yet measured:
there was no Docker on the development machine when M5 was written, and an
estimate would be a number nobody had seen.
