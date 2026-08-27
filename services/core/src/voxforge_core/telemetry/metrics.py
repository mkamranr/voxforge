"""Prometheus metrics, served on the loopback port everything else uses.

Scraping ``/metrics`` therefore requires already being on the machine (spec
§7). No push gateway and no remote write: ADR-017 keeps the transport out of
the tree entirely rather than shipping it disabled.

The metric set is deliberately small. Every one of these answers a question
somebody would actually ask about a queue -- how much is waiting, how long
things take, how often they fail -- rather than being added because the library
made it easy.

**These are per-process.** The worker increments them; the backend serves
``/metrics``. Anything that has to be true across both comes from
:class:`voxforge_core.telemetry.collector.JobStoreCollector`, which reads the
store instead.
"""

from __future__ import annotations

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

__all__ = [
    "METRICS_CONTENT_TYPE",
    "job_finished",
    "job_started",
    "observe_stage",
    "register",
    "registry",
    "render_metrics",
    "reset_metrics",
]

#: What Prometheus expects. Spelled out rather than imported from
#: prometheus_client.CONTENT_TYPE_LATEST so the response does not silently
#: change shape when the library updates.
METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

#: A registry of our own rather than the library's global default. The default
#: also carries process and GC collectors, and a test that asserts on the
#: output would then be asserting on this interpreter's memory usage.
registry = CollectorRegistry()

_jobs_started = Counter(
    "voxforge_jobs_started_total",
    "Jobs a worker has claimed.",
    ["kind"],
    registry=registry,
)

_jobs_finished = Counter(
    "voxforge_jobs_finished_total",
    "Jobs that reached a terminal state.",
    ["kind", "state"],
    registry=registry,
)

_job_seconds = Histogram(
    "voxforge_job_duration_seconds",
    "Wall-clock time from claim to terminal state.",
    ["kind"],
    # Buckets chosen from the measured numbers in docs/benchmarks.md rather
    # than from the library defaults, which top out at ten seconds -- useless
    # for a job class whose whole point is that it takes minutes.
    buckets=(0.5, 2, 5, 15, 60, 300, 900, 3600),
    registry=registry,
)

_stage_seconds = Histogram(
    "voxforge_stage_duration_seconds",
    "Wall-clock time for one stage of a job.",
    ["kind", "stage"],
    buckets=(0.1, 0.5, 2, 5, 15, 60, 300, 900),
    registry=registry,
)

# There is deliberately no queue-depth gauge here. Queue depth is a property
# of the store, not of whichever process happens to be holding this registry,
# and JobStoreCollector reads it at scrape time -- accurately, and across
# restarts. A gauge maintained in-process would show zero in the backend and
# the truth only in the worker, which is worse than no gauge.


def job_started(kind: str) -> None:
    """A worker claimed a job."""
    _jobs_started.labels(kind=kind).inc()


def job_finished(kind: str, state: str, seconds: float) -> None:
    """A job reached a terminal state."""
    _jobs_finished.labels(kind=kind, state=state).inc()
    _job_seconds.labels(kind=kind).observe(seconds)


def observe_stage(kind: str, stage: str, seconds: float) -> None:
    """One stage finished."""
    _stage_seconds.labels(kind=kind, stage=stage).observe(seconds)


def register(collector: object) -> None:
    """Add a collector that answers from somewhere other than this process."""
    registry.register(collector)  # type: ignore[arg-type]


def render_metrics() -> bytes:
    """The registry in Prometheus text format."""
    return generate_latest(registry)


def reset_metrics() -> None:
    """Clear every sample.

    Only for tests. Counters that reset in production make rate() lie, which
    is why this is not wired to anything a user can reach.
    """
    for collector in (_jobs_started, _jobs_finished, _job_seconds, _stage_seconds):
        collector.clear()
