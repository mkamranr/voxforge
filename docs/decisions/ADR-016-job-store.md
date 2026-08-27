# ADR-016 — Job store, event log, and checkpoints

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M4
- **Builds on:** [ADR-010](ADR-010-persistence.md)

## Context

Gap **G3**: *"Checkpoint after every pipeline stage. `kill -9` mid-dub then
relaunch resumes from the last completed stage."* Spec §9 puts a number on it:
a kill "loses at most one stage of work". Spec §8 additionally asks for SSE
with `after_seq` replay.

Three things have to be durable and consistent with each other: what a job is
doing, what it has finished, and what it has told clients.

## Decision

Three tables in the existing SQLite database, written inside one transaction
boundary per state change.

### Jobs and stages

A job has ordered stages. A stage records its state, its timings, and a
**checkpoint hash**. Stages that loop also record how many items they have
completed.

The invariant that matters: **a stage is marked complete only after its output
is durable.** Marking first and writing after would mean a kill in between
produces a job that skips a stage on resume and silently drops its work — the
exact failure G3 exists to prevent, arrived at from the other direction.

### Checkpoints are content-addressed

Reusing `voxforge_core.addressing` from M2. A stage's checkpoint is a hash of
its inputs; on resume, a stage whose hash matches a completed record is
skipped rather than re-run.

Content addressing rather than a boolean "done" flag, for a reason that pays
off later: if an input changes, the hash changes, and the stage re-runs
automatically. That is not a resume feature — it is exactly the mechanism gap
**G1**'s incremental re-dub needs in M6, where changing one word must
regenerate that segment and its two crossfade neighbours and nothing else. The
same table serves both, and M6 gets the hard part already built and tested.

### Within-stage checkpointing

Stages that loop — synthesizing 500 segments, transcribing a long recording —
checkpoint per item. Spec §9 only asks for per-stage, so this goes further
deliberately: a per-stage-only model makes a forty-minute synthesis atomic, and
an interruption discards all of it. That is precisely the case where resume
matters and the one a user would notice.

### The event log and SSE replay

Every event carries a **per-job monotonic sequence number**, allocated inside
the same transaction as the state change it describes. A reconnecting client
sends `after_seq=N` and receives everything after N.

Durable rather than in-memory, so replay survives a backend restart and not
merely a dropped connection — which is the case that matters, because a
restart is exactly when a client most needs to catch up.

**Sequence allocation is per job, not global.** A global counter would make
every job's stream contend on one row, and a client watching one job would
receive sequence numbers with unexplained gaps where other jobs' events fell.

## Retention

The event log grows without bound unless something stops it, and an unbounded
log grows until someone notices — usually as a support ticket about a slow
application.

- Events for a **terminal** job (succeeded, failed, cancelled) are pruned
  **seven days** after it finished.
- Events for a live job are never pruned, whatever their age.
- Pruning runs on startup and daily, not on every write, so the cost is not
  paid in the hot path.

Seven days rather than a smaller number because the events are small and their
value is diagnostic — "why did last Tuesday's dub fail" is a real question, and
a log that has already been tidied away cannot answer it.

## Consequences

- Job state changes and their events are written together. A client cannot see
  an event for a transition the database does not have, and cannot miss one for
  a transition it does.
- Resume is a query, not a replay: find the last completed stage, start the
  next one. There is no re-execution of work already done, which is what
  distinguishes this from a retry.
- A crashed worker leaves a stage marked running. On restart that is
  recognised — a running stage with no live worker is an interrupted one — and
  the job resumes from the stage before it. The write-output-then-mark
  invariant is what makes discarding that stage safe.
- SQLite's WAL mode (ADR-010) matters more now: the worker writes progress
  while the API reads it, continuously, and without WAL the UI would block
  behind every checkpoint.
