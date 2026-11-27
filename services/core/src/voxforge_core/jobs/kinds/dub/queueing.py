"""Queueing re-dubs and exports, and keeping the queue short (ADR-023).

An edit queues a ``redub`` unless one for that dub is already queued, in
which case the edit joins it: the queued job reads the project when it
starts, so it will see the edit. That is coalescing, not debouncing, so no
edit waits on a timer.

A re-dub makes the download stale, so it ends by queueing an ``export``.
An export takes minutes for a long film, and the worker runs one job at a
time (ADR-015), so an export must never stand between an edit and its
re-dub:

- queueing a re-dub cancels a queued export for that dub;
- a running export asks :func:`redub_waiting` while ffmpeg runs, and gives
  way when the answer is yes.

The re-dub then queues a fresh export when it finishes. The check-then-create
is not atomic across processes. A race costs one extra job that finds nothing
to do, which is cheaper than a lock shared between the API and the worker.
"""

from __future__ import annotations

from voxforge_core.jobs.records import JobRecord, StageSpec
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore

__all__ = [
    "EXPORT_KIND",
    "EXPORT_STAGES",
    "REDUB_KIND",
    "REDUB_STAGES",
    "enqueue_export",
    "enqueue_redub",
    "redub_waiting",
]

REDUB_KIND = "redub"
REDUB_STAGES = ("plan", "translate", "synthesize", "fit", "patch")
EXPORT_KIND = "export"
EXPORT_STAGES = ("mux",)


def _queued(jobs: JobStore, kind: str, dub_id: str) -> list[JobRecord]:
    return [
        job
        for job in jobs.list_jobs(states=[JobState.QUEUED], limit=200)
        if job.kind == kind and job.request.get("dub_id") == dub_id
    ]


def redub_waiting(jobs: JobStore, dub_id: str) -> bool:
    """Whether a re-dub of ``dub_id`` is queued, which an export gives way to."""
    return bool(_queued(jobs, REDUB_KIND, dub_id))


def enqueue_redub(jobs: JobStore, dub_id: str) -> str:
    """Queue a re-dub of ``dub_id``, or return the one already queued."""
    for export in _queued(jobs, EXPORT_KIND, dub_id):
        jobs.request_cancel(export.id)
    waiting = _queued(jobs, REDUB_KIND, dub_id)
    if waiting:
        return waiting[0].id
    return jobs.create(
        REDUB_KIND, {"dub_id": dub_id}, [StageSpec(name) for name in REDUB_STAGES]
    )


def enqueue_export(jobs: JobStore, dub_id: str) -> str:
    """Queue an export of ``dub_id``, or return the one already queued."""
    waiting = _queued(jobs, EXPORT_KIND, dub_id)
    if waiting:
        return waiting[0].id
    return jobs.create(
        EXPORT_KIND, {"dub_id": dub_id}, [StageSpec(name) for name in EXPORT_STAGES]
    )
