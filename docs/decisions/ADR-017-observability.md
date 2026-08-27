# ADR-017 — Observability without an exporter

- **Status:** Accepted
- **Date:** 2026-08-27
- **Milestone:** M4

## Context

Spec §8 asks M4 for "OpenTelemetry spans, Prometheus metrics, structured logs".
Spec §9 requires telemetry to be **off until explicit consent**, and §1 calls
the product local-first.

Those two pull in opposite directions if "observability" is taken to mean
"ships data somewhere". It does not have to.

## Decision

OpenTelemetry SDK, `prometheus-client`, and JSON logs — all **in-process, with
no OTLP exporter anywhere in the tree**, and all behind an environment flag
that is off by default.

- **Spans** are recorded by an in-memory span processor with a bounded ring
  buffer, readable at `/v1/debug/traces`.

  **The buffer is per process.** Job stages become spans in the *worker*, and
  that endpoint reads the *backend's* buffer, so job spans do not appear there
  — the first version of this shipped an endpoint that returned an empty list
  every time, which looks like an answer and is not one. The backend now traces
  its own requests, which is a real question worth asking of it, and the
  question the worker's spans would answer is already answered durably by the
  event log: `job_stage` carries `started_at` and `finished_at`, and
  `voxforge jobs show` prints them.
- **Metrics** are exposed at `/metrics` in Prometheus text format, on the same
  loopback-bound port as everything else (spec §7). Scraping it requires
  already being on the machine.

  Job metrics are **read from the store at scrape time**, not accumulated in
  the serving process. Jobs run in the worker (ADR-015) and `/metrics` is
  served by the backend, so counters incremented where the work happens are
  invisible to anything scraping — the first version of this shipped an
  endpoint that reported nothing at all about the queue. Querying the store is
  also the better answer: it cannot drift from reality and it survives a
  restart, which an in-process counter does not.
- **Logs** become JSON when the flag is set, plain text otherwise. A developer
  reading a terminal wants text; a script parsing a bug report wants JSON.

### Nothing leaves the machine

There is no OTLP exporter, no collector endpoint, and no configuration that
would add one. This is not the default-off posture that §9 requires — it is a
stronger claim, and a cheaper one to keep true: a setting that *could* send
telemetry has to be verified off, whereas an absent exporter has nothing to
verify. `scripts/ci-local.sh` greps the tree for one and fails if it appears,
so the property is enforced rather than asserted.

The corollary, stated plainly: **telemetry consent has nothing to consent to at
M4.** No consent prompt ships, because there is no transmission to permit. When
one becomes possible, the prompt ships with it.

## What this gives up

M9's remote workers will not have cross-machine tracing. A job spanning a
laptop and a desktop will produce two disjoint sets of spans with no parent
link between them, and correlating them will be manual.

That is a real cost and worth naming now rather than discovering later. Adding
an exporter at M9 is then a deliberate decision with a consent prompt attached,
made by someone looking directly at the tradeoff — which is the right way for
data to start leaving a local-first application, and the opposite of it
happening because an exporter was already wired up and only needed a URL.

## Options considered

### A. In-process only — *chosen*

Everything above. Costs cross-machine tracing at M9.

### B. OTLP exporter, disabled by default

- **For:** M9 works with a configuration change.
- **Against:** The capability exists from the day it ships, gated by a default.
  Defaults are changed by mistake; absent code is not. For an application whose
  entire premise is that audio does not leave the machine, "we ship the pipe but
  keep the tap closed" is the weaker guarantee.

### C. No OpenTelemetry at all, just logs and metrics

- **For:** One fewer dependency (5 packages, ~1.2 MB).
- **Against:** Spans are the part that actually answers the question a
  multi-stage job raises. A log line per stage records that a stage happened;
  a span records what it cost and what nested inside it. Re-implementing that
  badly to avoid a dependency is not a saving.

## Consequences

- Dependency weight: `opentelemetry-sdk` and `prometheus-client` resolve to 5
  packages (`opentelemetry-api`, `opentelemetry-sdk`,
  `opentelemetry-semantic-conventions`, `prometheus-client`,
  `typing-extensions`). No transport, no gRPC, no protobuf — those come with
  the exporter that is not being added.
- The span buffer is bounded and in memory. Spans are lost on restart, which is
  acceptable for a debugging aid and would not be for the durable event log in
  [ADR-016](ADR-016-job-store.md). The two are separate on purpose.
- **Duration histograms are not exported.** They are recorded in the worker,
  and the store-derived collector cannot produce a histogram — only counts and
  gauges. Getting them out would need either prometheus_client's multiprocess
  mode (a shared directory, files to reap, and gauge semantics that need care)
  or a second HTTP listener in the worker. Neither is worth it for a
  single-machine tool at M4, and both become the wrong shape once M9 puts
  workers on other machines. The timings are still visible per-stage in the
  event log and in `/v1/debug/traces`; what is missing is the aggregate.
- `/metrics` and `/v1/debug/traces` are only mounted when the flag is set, so
  a default installation does not expose them at all.
