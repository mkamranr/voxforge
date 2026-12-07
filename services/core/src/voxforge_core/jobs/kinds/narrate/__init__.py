"""``narrate``: a book to an ``.m4b`` (ADR-026).

``plan → render → assemble → export``. The request is ``{"book_id": ...}``;
the book's script and cast are read when the job starts, so an edit queued
behind a running render is picked up by the next one.

``plan`` has no address and runs on every attempt: it is cheap, and a resume
after an edit should see the edit. ``render`` and ``assemble`` are addressed
by what they consume, and within them every piece and chapter is found by its
own address, so a resume repeats at most the paragraph that was being spoken.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from voxforge_core.jobs.definitions import (
    JobContext,
    JobDefinition,
    StageDefinition,
)
from voxforge_core.jobs.kinds.narrate.common import KIND, STAGE_NAMES, NarrateServices
from voxforge_core.jobs.kinds.narrate.exporting import export
from voxforge_core.jobs.kinds.narrate.planning import plan
from voxforge_core.jobs.kinds.narrate.rendering import (
    assemble,
    assemble_address,
    render,
    render_address,
)
from voxforge_core.jobs.records import StageSpec
from voxforge_core.jobs.store import JobStore

__all__ = ["KIND", "STAGE_NAMES", "NarrateServices", "definition", "enqueue_narrate"]

_Stage = Callable[[NarrateServices, JobContext, Mapping[str, Any]], dict[str, Any]]


def _bound(services: NarrateServices, stage: _Stage) -> Any:
    def run(context: JobContext, previous: Mapping[str, Any], /) -> dict[str, Any]:
        return stage(services, context, previous)

    return run


def definition(services: NarrateServices) -> JobDefinition:
    """A ``narrate`` job backed by ``services``."""
    return JobDefinition(
        kind=KIND,
        stages=(
            StageDefinition("plan", _bound(services, plan)),
            StageDefinition("render", _bound(services, render), address=render_address),
            StageDefinition(
                "assemble", _bound(services, assemble), address=assemble_address
            ),
            # No address: it compares the book's last export itself, and a
            # skipped export would leave the row pointing at a stale file.
            StageDefinition("export", _bound(services, export)),
        ),
    )


def enqueue_narrate(jobs: JobStore, book_id: str) -> str:
    """Queue a render of ``book_id``, or return the one already queued.

    Like a re-dub (ADR-023), a render reads the book when it starts, so a
    second request while one waits would only repeat it.
    """
    from voxforge_core.jobs.state import JobState

    for job in jobs.list_jobs(states=[JobState.QUEUED], limit=200):
        if job.kind == KIND and job.request.get("book_id") == book_id:
            return job.id
    return jobs.create(KIND, {"book_id": book_id}, [StageSpec(n) for n in STAGE_NAMES])
