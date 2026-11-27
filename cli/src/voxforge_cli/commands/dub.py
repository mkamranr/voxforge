"""Dubbing a file from a terminal.

Queues the dub the same way the API does (``start_dub``), into the database
the worker reads, so the CLI needs no running HTTP server, only the worker
that the api container supervises. ``--wait`` follows the job through its
nine stages and prints where the file went.

Inside the container the export is at ``/data/exports/...``, on a volume the
host cannot browse. So the success message also gives the API route that
downloads it.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from pathlib import Path

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile
from voxforge_core.jobs.kinds.dub.projects import DubOrder, start_dub
from voxforge_core.jobs.records import JobRecord
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore

__all__ = ["cmd_dub", "wait_for"]

_TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})


def wait_for(
    store: JobStore,
    job_id: str,
    *,
    on_stage: Callable[[str], None],
    interval_s: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> JobRecord:
    """Poll until the job finishes, reporting each stage as it starts."""
    announced: set[str] = set()
    while True:
        job = store.get(job_id)
        if job is None:
            raise LookupError(f"job {job_id} disappeared")
        for stage in job.stages:
            if stage.state is not StageState.PENDING and stage.name not in announced:
                announced.add(stage.name)
                on_stage(stage.name)
        if job.state in _TERMINAL:
            return job
        sleep(interval_s)


def _voice_id(context: Context, name: str) -> str | None:
    with session_scope(context.database()) as session:  # type: ignore[arg-type]
        profile = session.query(VoiceProfile).filter_by(name=name).one_or_none()
        return profile.id if profile is not None else None


def cmd_dub(context: Context, args: argparse.Namespace) -> int:
    """Queue a dub, and optionally wait for it."""
    reporter = context.reporter

    voice_id: str | None = None
    if args.voice:
        voice_id = _voice_id(context, args.voice)
        if voice_id is None:
            reporter.failure(
                f"no voice profile named {args.voice!r}. List them with "
                "`voxforge voices list`.",
                code="not_found",
            )
            return int(ExitCode.NOT_FOUND)

    order = DubOrder(
        source=Path(args.path),
        target_language=args.to,
        source_language=args.source_language,
        separate=args.separate,
        bed_level=args.bed_level,
        voice_profile_id=voice_id,
        watermark=not args.no_watermark,
        watermark_disabled_reason=args.watermark_reason,
    )
    db = context.database()
    store = JobStore(db)  # type: ignore[arg-type]
    try:
        dub_id, job_id = start_dub(db, store, order)  # type: ignore[arg-type]
    except FileNotFoundError as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)
    except ValueError as error:
        reporter.failure(str(error), code="policy")
        return int(ExitCode.POLICY)

    if voice_id is None:
        reporter.note("No --voice: this dub makes subtitles only.")
    data: dict[str, object] = {"dub_id": dub_id, "job_id": job_id}
    if not args.wait:
        reporter.success(
            f"Queued dub {dub_id} (job {job_id[:12]}). Follow it with "
            f"`voxforge jobs show {job_id}`.",
            data,
        )
        return int(ExitCode.OK)

    job = wait_for(store, job_id, on_stage=lambda name: reporter.note(f"… {name}"))
    if job.state is not JobState.SUCCEEDED:
        reporter.failure(job.error or f"the dub was {job.state.value}", code="failed")
        return int(ExitCode.FAILURE)

    output = (job.result or {}).get("output_path")
    data["output_path"] = output
    if output:
        reporter.success(
            f"Dubbed: {output}\nDownload it with GET /v1/dubs/{dub_id}/output",
            data,
        )
    else:
        reporter.success(f"Done. Subtitles: GET /v1/dubs/{dub_id}/subtitles", data)
    return int(ExitCode.OK)
