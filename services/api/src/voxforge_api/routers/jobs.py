"""Submitting jobs, watching them, and cancelling them.

The interesting route is the event stream. Everything else is CRUD over the
store; the stream is where ADR-016's durable sequence numbers earn their place,
because a client that drops its connection -- or a backend that restarts --
resumes from exactly where it left off rather than from the beginning or from
nothing.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.jobs import JobCreate, JobEventRead, JobRead, StageRead
from voxforge_core.jobs.kinds import dub, synthesize, transcribe
from voxforge_core.jobs.records import JobRecord, StageSpec
from voxforge_core.jobs.state import JobState

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])

#: The stage names each kind runs, mirrored from the definitions in
#: voxforge_core.jobs.kinds. The backend does not build the definitions -- they
#: need engines, which belong to the worker -- but a job's stage list is
#: written when it is submitted, so the names have to be known here.
#:
#: A tuple per kind rather than importing the definitions, because importing
#: them would mean constructing the services, which would mean the backend
#: holding a second set of engine handles for no reason.
#:
#: test_job_stage_names.py asserts this copy still matches the originals. It is
#: a mirror, and a mirror nothing checks is a mirror that drifts.
STAGE_NAMES: dict[str, tuple[str, ...]] = {
    synthesize.KIND: ("plan", "render", "assemble"),
    transcribe.KIND: ("probe", "transcribe", "cleanup"),
    # Core owns this one, because the CLI queues dubs too.
    dub.KIND: dub.STAGE_NAMES,
}

#: How long the stream waits for a new event before sending a keep-alive. Some
#: proxies and some clients drop a connection that has been silent for a while,
#: and a job that is quietly rendering for two minutes is exactly that.
POLL_SECONDS = 0.5
KEEPALIVE_SECONDS = 15.0

#: States after which no further events can arrive, so the stream may close.
TERMINAL_STATES = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})


def _to_read(job: JobRecord) -> JobRead:
    return JobRead(
        id=job.id,
        kind=job.kind,
        state=job.state.value,
        progress=job.progress,
        attempts=job.attempts,
        error=job.error,
        result=job.result,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        stages=[
            StageRead(
                position=stage.position,
                name=stage.name,
                state=stage.state.value,
                items_total=stage.items_total,
                items_done=stage.items_done,
                fraction=stage.fraction,
                started_at=stage.started_at,
                finished_at=stage.finished_at,
                error=stage.error,
            )
            for stage in job.stages
        ],
    )


@router.post("", response_model=JobRead, status_code=201, summary="Submit a job")
@access(AccessClass.ADMINISTRATION)
async def submit(payload: JobCreate, resources: ResourcesDep) -> JobRead:
    """Queue a job. Returns immediately; watch the event stream for progress."""
    names = STAGE_NAMES.get(payload.kind)
    if names is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"unknown job kind {payload.kind!r}; expected one of {sorted(STAGE_NAMES)}",
        )

    store = resources.require_jobs()
    job_id = store.create(
        payload.kind, payload.request, [StageSpec(name) for name in names]
    )
    created = store.get(job_id)
    if created is None:  # pragma: no cover - written in the same call
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "job lost")
    return _to_read(created)


@router.get("", response_model=list[JobRead], summary="List jobs")
@access(AccessClass.CONSUMPTION)
async def list_jobs(
    resources: ResourcesDep, state: str | None = None, limit: int = 50
) -> list[JobRead]:
    """Most recent first. Stages are omitted; fetch one job to see them."""
    states = None
    if state is not None:
        try:
            states = [JobState(state)]
        except ValueError:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"unknown state {state!r}; expected one of "
                f"{sorted(member.value for member in JobState)}",
            ) from None

    return [
        _to_read(job)
        for job in resources.require_jobs().list_jobs(states=states, limit=limit)
    ]


@router.get("/{job_id}", response_model=JobRead, summary="One job with its stages")
@access(AccessClass.CONSUMPTION)
async def get_job(job_id: str, resources: ResourcesDep) -> JobRead:
    """One job, including every stage and how far through it is."""
    job = resources.require_jobs().get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
    return _to_read(job)


@router.post("/{job_id}/cancel", response_model=JobRead, summary="Cancel a job")
@access(AccessClass.CONSUMPTION)
async def cancel(job_id: str, resources: ResourcesDep) -> JobRead:
    """Ask a job to stop.

    Returns as soon as the request is recorded. A queued job is cancelled
    outright; a running one goes to ``cancelling`` and reaches ``cancelled``
    when the worker confirms its engine is gone. The interface should show that
    intermediate state rather than pretending the job stopped instantly.
    """
    store = resources.require_jobs()
    if store.get(job_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")

    store.request_cancel(job_id)
    current = store.get(job_id)
    if current is None:  # pragma: no cover - deleted mid-request
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")
    return _to_read(current)


@router.get(
    "/{job_id}/events",
    response_model=list[JobEventRead],
    summary="Replay a job's events",
)
@access(AccessClass.CONSUMPTION)
async def events(
    job_id: str, resources: ResourcesDep, after_seq: int = -1, limit: int = 500
) -> list[JobEventRead]:
    """Events after ``after_seq``, as a plain list.

    ``-1`` means everything: sequence numbers start at zero, so "I have seen
    nothing" has to be expressible as something other than zero. This is the
    non-streaming form, for a client that would rather poll.
    """
    store = resources.require_jobs()
    if store.get(job_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")

    return [
        JobEventRead(
            seq=event.seq,
            type=event.type,
            payload=event.payload,
            created_at=event.created_at,
        )
        for event in store.events_after(job_id, after_seq=after_seq, limit=limit)
    ]


def _sse(event: JobEventRead) -> str:
    """One Server-Sent Event.

    The ``id:`` field is the durable sequence number, not a counter local to
    this connection. That is what makes browser auto-reconnection work: the
    EventSource implementation sends the last id it saw back as
    ``Last-Event-ID``, and the handler below resumes from it. A per-connection
    counter would resume from the wrong place, which is worse than not
    resuming at all because it looks like it worked.

    There is deliberately **no** ``event:`` field, even though the type would
    fit there and would look tidier in devtools. A named event only reaches a
    listener registered for that exact name, so a client using ``onmessage``
    receives nothing at all -- and a client that registers names silently
    misses every type added after it was written. The type travels in the
    JSON, where a consumer meeting something newer than itself ignores it
    rather than losing the events around it, which is the contract
    voxforge_core.jobs.events sets out.
    """
    data = json.dumps(
        {"seq": event.seq, "type": event.type, "payload": event.payload},
        ensure_ascii=False,
    )
    return f"id: {event.seq}\ndata: {data}\n\n"


@router.get("/{job_id}/stream", summary="Watch a job (Server-Sent Events)")
@access(AccessClass.CONSUMPTION)
async def stream(
    job_id: str, request: Request, resources: ResourcesDep, after_seq: int | None = None
) -> StreamingResponse:
    """Stream a job's events, resuming from wherever the client left off.

    Resume position, in order of preference: the ``after_seq`` query parameter,
    then the ``Last-Event-ID`` header a reconnecting EventSource sends
    automatically, then -1 for everything.

    The stream closes once the job is terminal and its last event has been
    sent. A client watching a finished job therefore gets the whole history and
    a clean end, rather than an open connection that never says anything.
    """
    store = resources.require_jobs()
    if store.get(job_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such job")

    start = after_seq if after_seq is not None else _last_event_id(request)

    async def generate() -> AsyncIterator[str]:
        cursor = start
        idle = 0.0
        while True:
            if await request.is_disconnected():
                return

            # The store is synchronous SQLite. Run it off the event loop, or a
            # single slow read blocks every other request the backend is
            # serving -- including the one that would cancel this job.
            batch = await run_in_threadpool(store.events_after, job_id, cursor, 200)
            for event in batch:
                cursor = event.seq
                yield _sse(
                    JobEventRead(
                        seq=event.seq,
                        type=event.type,
                        payload=event.payload,
                        created_at=event.created_at,
                    )
                )

            if batch:
                idle = 0.0
            else:
                # Checked only when the batch was empty. Checking first would
                # race: a job can reach a terminal state between the last read
                # and this one, and closing then would drop its final events.
                job = await run_in_threadpool(store.get, job_id)
                if job is None or job.state in TERMINAL_STATES:
                    return

                idle += POLL_SECONDS
                if idle >= KEEPALIVE_SECONDS:
                    idle = 0.0
                    # A comment line. Keeps proxies and clients from dropping a
                    # connection that is quiet because the work is slow.
                    yield ": keep-alive\n\n"

            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            # Nginx and friends buffer streamed responses by default, which
            # turns per-sentence progress into one burst at the end.
            "X-Accel-Buffering": "no",
        },
    )


def _last_event_id(request: Request) -> int:
    """The sequence number a reconnecting EventSource reports having seen.

    A malformed header is treated as "I have seen nothing" rather than as an
    error: the alternative is refusing to reconnect a client, which is a worse
    outcome than replaying a few events it already had.
    """
    raw = request.headers.get("Last-Event-ID")
    if raw is None:
        return -1
    try:
        return int(raw)
    except ValueError:
        return -1
