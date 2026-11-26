# `services/worker`

Runs jobs in a process of their own, supervised by the backend exactly as
engines are. See [ADR-015](../../docs/decisions/ADR-015-worker-process.md).

**M4 (now):** one local worker, FIFO, one job at a time. Claims queued jobs
from the shared SQLite store, runs their stages, checkpoints as it goes, and
exits when its parent does.

**M5:** deployed inside the api container, still the backend's child, so the
M4 process tree and its kill tests carry over unchanged and SQLite is opened by
one container only (ADR-018). It reaches engines through their gateways when
`VOXFORGE_RUNTIME=container`, which it inherits from the backend.

**M10 (later):** the same worker reached over an authenticated network channel,
so a second machine can be enrolled as compute. That is why this is a separate
process now rather than a thread pool -- ADR-015 records the reasoning and the
cost.

The process tree is three deep:

```
backend ──stdin pipe──▶ worker ──stdin pipe──▶ engine
```

Each parent holds the next one's stdin and never writes to it. Whatever kills a
process -- including a signal that runs no cleanup code -- closes that pipe and
collapses everything below it.
