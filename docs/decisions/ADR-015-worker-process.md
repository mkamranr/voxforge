# ADR-015 — Jobs run in a separate worker process

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M4
- **Builds on:** [ADR-011](ADR-011-engine-process-isolation.md)

## Context

Spec §8 asks M4 for a persisted queue with cancellation "that actually kills
subprocesses". Something has to run the jobs. The options are threads inside
the backend, or a process of its own.

Spec §3 also promises distributed workers in M9 — "enrol a second machine as a
compute worker over an authenticated channel". Whatever runs jobs in M4 is
either the thing that grows into that, or the thing that gets replaced by it.

## Decision

**A separate worker process**, supervised the same way engines are.

Not a new supervision pattern: `EngineProcess` from M2 already spawns a child,
speaks newline-delimited JSON to it, drains its stderr, and holds its stdin
open as a parent-death pipe. The worker reuses that shape, so there is one
mechanism to understand rather than two.

## The part that matters: the tree is now three deep

```
backend ──stdin pipe──▶ worker ──stdin pipe──▶ engine
```

This is the substance of the decision rather than an implementation detail,
because every lifecycle question now has to reach through two boundaries:

- **Cancellation** must terminate the engine, not merely mark a row cancelled
  and leave a model running. Spec §8 says "cancellation that actually kills
  subprocesses" and the word *actually* is doing work in that sentence.

  Two mechanisms, because one is not enough. A looping stage checks between
  items, which is right for a render: it stops promptly and leaves a clean
  checkpoint. A stage that is *one* long call has no items to check between --
  an hour of transcription is a single blocking request -- so a watchdog thread
  polls the cancel flag and stops the engine out from under it. The blocked
  call then fails, and the runner reports a cancellation rather than a failure
  because the flag is set. Reporting an engine crash to someone who pressed
  Cancel would be technically accurate and the wrong answer.
- **Shutdown** must not leave a worker or an engine behind. M0 found an orphan
  bug at one level (`uv run` making Python a grandchild) and M2 found the same
  class again with the supervisor's `Drop`. Adding a level adds a place for it
  to recur.
- **Crash recovery**: a worker that dies mid-job leaves the job row claiming a
  stage it never finished, which is what the checkpointing in
  [ADR-016](ADR-016-job-store.md) is for.

The M0 parent-death pipe extends down the whole chain. Each process holds the
next one's stdin and never writes to it; whatever kills a process — including a
signal that runs no cleanup code — closes that pipe and collapses everything
below it. That property is the reason the pipe was chosen over a destructor in
M0, and it is worth more now that there are two of them.

## Options considered

### A. Separate worker process — *chosen*

- **For:** M9's remote workers become the same worker over a network rather
  than a rewrite. A runaway job cannot degrade the API serving it. Job
  execution and request handling have genuinely different failure modes and
  now fail separately.
- **Against:** IPC for progress reporting, a second lifecycle, and a harder
  debugging story — a stack trace now lives in a process the user never
  started. Mitigated by capturing worker stderr the way engine stderr already
  is.

### B. In-process thread pool

- **For:** Much simpler. Step-level resume already covers the crash case, so
  durability does not actually depend on process separation.
- **Against:** M9 rewrites it. A synthesis holding the GIL degrades the API
  that is meant to report its progress.

### C. Threads now, extract later

- **Against:** An interface designed for a boundary that does not exist tends
  to be wrong about it. ADR-011's engine boundary worked because it was
  load-bearing from the first day; a notional one would not have been.

## Consequences

- One worker, FIFO, no priorities. Concurrency, priorities, and routing by
  engine capability are M9's problem, and inventing them now would be
  inventing them without a workload.
- The worker owns engine processes rather than the backend doing so. The
  backend keeps its own engine handles for the synchronous paths that predate
  M4; consolidating those is follow-up work, and doing it in the same change as
  introducing the worker would make both harder to review.
- Killing the backend must leave nothing behind, and there is an integration
  test that asserts exactly that, three levels down.
