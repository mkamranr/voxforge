"""Inspecting the job queue from a terminal.

Read-only, and it reads the database rather than calling the backend. That is
deliberate: the most useful moment to ask "what is this job doing" is when
something is wrong, and requiring a healthy HTTP server to answer means the
tool stops working exactly when it is needed. The store is the source of truth;
the API is one reader of it.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from typing import Any

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore

__all__ = ["cmd_jobs"]

_LIST_COLUMNS = ["id", "kind", "state", "progress", "age"]
_STAGE_COLUMNS = ["#", "stage", "state", "items", "error"]
_EVENT_COLUMNS = ["seq", "type", "detail"]


def _store(context: Context) -> JobStore:
    return JobStore(context.database())  # type: ignore[arg-type]


def _age(when: datetime | None) -> str:
    """A relative time a human can read at a glance."""
    if when is None:
        return "-"
    # SQLAlchemy returns these timezone-aware, but a database written by an
    # older build might not; assume UTC rather than crash on the subtraction.
    moment = when if when.tzinfo is not None else when.replace(tzinfo=UTC)
    seconds = (datetime.now(UTC) - moment).total_seconds()
    if seconds < 90:
        return f"{seconds:.0f}s ago"
    if seconds < 5400:
        return f"{seconds / 60:.0f}m ago"
    return f"{seconds / 3600:.1f}h ago"


def cmd_jobs(context: Context, args: argparse.Namespace) -> int:
    """Dispatch a ``voxforge jobs`` subcommand."""
    actions = {"list": _list, "show": _show, "events": _events}
    return actions[args.jobs_action](context, args)


def _list(context: Context, args: argparse.Namespace) -> int:
    """Recent jobs, newest first."""
    states = [JobState(args.state)] if args.state else None
    jobs = _store(context).list_jobs(states=states, limit=args.limit)

    # Ids are truncated for the human table and never for JSON. A machine
    # reading this output is going to feed the id straight back into
    # `jobs show`, and half an id is worse than a wide column.
    shorten = not context.reporter.as_json

    context.reporter.table(
        [
            {
                "id": job.id[:12] if shorten else job.id,
                "kind": job.kind,
                "state": job.state.value,
                "progress": f"{job.progress * 100:.0f}%",
                "age": _age(job.created_at),
            }
            for job in jobs
        ],
        _LIST_COLUMNS,
    )
    return int(ExitCode.OK)


def _show(context: Context, args: argparse.Namespace) -> int:
    """One job, its stages, and how far each got."""
    job = _store(context).get(args.job_id)
    if job is None:
        context.reporter.failure(f"no job with id {args.job_id}", code="not_found")
        return int(ExitCode.NOT_FOUND)

    payload: dict[str, Any] = {
        "id": job.id,
        "kind": job.kind,
        "state": job.state.value,
        "progress": round(job.progress, 3),
        "attempts": job.attempts,
        "error": job.error,
        "result": job.result,
        "stages": [
            {
                "position": stage.position,
                "name": stage.name,
                "state": stage.state.value,
                "items_done": stage.items_done,
                "items_total": stage.items_total,
                "error": stage.error,
            }
            for stage in job.stages
        ],
    }

    if context.reporter.as_json:
        context.reporter.success("", payload)
    else:
        _print_job(context, job.id, job.kind, job.state, job.error, payload)

    # A failed job exits non-zero, so `voxforge jobs show X && deploy` behaves
    # the way anyone writing that line would expect.
    return int(ExitCode.FAILURE if job.state is JobState.FAILED else ExitCode.OK)


def _print_job(
    context: Context,
    job_id: str,
    kind: str,
    state: JobState,
    error: str | None,
    payload: dict[str, Any],
) -> None:
    context.reporter.success(f"{job_id}  {kind}  {state.value}")
    if error:
        context.reporter.warn(error)
    context.reporter.table(
        [
            {
                "#": str(stage["position"]),
                "stage": str(stage["name"]),
                "state": str(stage["state"]),
                "items": (
                    f"{stage['items_done']}/{stage['items_total']}"
                    if stage["items_total"]
                    else ""
                ),
                "error": str(stage["error"] or ""),
            }
            for stage in payload["stages"]
        ],
        _STAGE_COLUMNS,
    )


def _events(context: Context, args: argparse.Namespace) -> int:
    """Replay a job's event log.

    The same durable sequence the SSE stream replays, read directly -- so a
    job's timeline survives the backend that produced it, which is exactly
    when someone wants to read it.
    """
    store = _store(context)
    if store.get(args.job_id) is None:
        context.reporter.failure(f"no job with id {args.job_id}", code="not_found")
        return int(ExitCode.NOT_FOUND)

    events = store.events_after(args.job_id, after_seq=args.after, limit=args.limit)
    context.reporter.table(
        [
            {
                "seq": str(event.seq),
                "type": event.type,
                "detail": _describe(event.payload),
            }
            for event in events
        ],
        _EVENT_COLUMNS,
    )
    return int(ExitCode.OK)


def _describe(payload: dict[str, Any]) -> str:
    """A one-line rendering of an event payload.

    Picks the fields worth seeing rather than dumping JSON: a timeline is for
    reading, and ``--json`` is there for anything that wants all of it.
    """
    for key in ("error", "message", "reason", "name"):
        if payload.get(key):
            value = str(payload[key])
            done, total = payload.get("items_done"), payload.get("items_total")
            if done is not None and total:
                return f"{value} ({done}/{total})"
            return value
    return ""
