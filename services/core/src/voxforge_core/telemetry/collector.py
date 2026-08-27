"""Job metrics read from the store at scrape time.

The worker records durations in its own process, and ``/metrics`` is served by
the backend. Two processes, two registries -- so the counters the worker
increments are invisible to anything scraping, which is how the first version
of this shipped an endpoint that served nothing about jobs at all.

The fix is not to ship metrics between processes. It is to notice that the
store already knows the answer: it holds every job, every state, and every
stage timing, durably. A collector that queries at scrape time is more accurate
than counters would be -- it cannot drift, and it survives a restart, which
in-process counters do not.

What this cannot give you is a histogram. Those live in the worker and are not
exported; see ADR-017.
"""

from __future__ import annotations

from collections.abc import Iterable

from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import Engine, func, select

from voxforge_core.db.base import session_scope
from voxforge_core.db.jobs import Job
from voxforge_core.jobs.state import JobState

__all__ = ["JobStoreCollector"]


class JobStoreCollector(Collector):
    """Reports job counts from the database whenever Prometheus asks."""

    def __init__(self, engine: Engine) -> None:
        """Read jobs from the database behind ``engine``."""
        self.engine = engine

    def collect(self) -> Iterable[Metric]:
        """One gauge per job state, plus the queue depth.

        Gauges rather than counters, and deliberately so: these are a snapshot
        of what the store holds, not a monotonic tally of events seen by this
        process. Calling a snapshot a counter would make ``rate()`` produce
        confident nonsense.

        A failed query yields no samples rather than raising. A scrape endpoint
        that 500s during an incident is the worst possible time for it.
        """
        by_state = GaugeMetricFamily(
            "voxforge_jobs",
            "Jobs in the store, by kind and state.",
            labels=["kind", "state"],
        )
        queued = GaugeMetricFamily("voxforge_jobs_queued", "Jobs waiting for a worker.")

        try:
            rows = self._counts()
        except Exception:  # pragma: no cover - defensive; see the docstring
            return []

        waiting = 0
        for kind, state, count in rows:
            by_state.add_metric([kind, state], count)
            if state == JobState.QUEUED.value:
                waiting += count

        queued.add_metric([], waiting)
        return [by_state, queued]

    def _counts(self) -> list[tuple[str, str, int]]:
        with session_scope(self.engine) as session:
            return [
                (str(kind), str(state), int(count))
                for kind, state, count in session.execute(
                    select(Job.kind, Job.state, func.count()).group_by(
                        Job.kind, Job.state
                    )
                )
            ]
