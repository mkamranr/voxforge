"""Inspecting dubbing projects and re-dubbing them, from a terminal.

``voxforge dub <file>`` starts a project. This group works on the projects
that exist: list them, show one with its re-dub state, and force a re-dub
(ADR-023). It is a group of its own, rather than ``dub redub``, because
``dub`` takes a file path and a file could be called ``redub``.
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from voxforge_cli.commands._context import Context
from voxforge_cli.commands.dub import wait_for
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.db.base import session_scope
from voxforge_core.db.dubs import Dub
from voxforge_core.dubbing.speaker_store import speaker_summaries
from voxforge_core.jobs.kinds.dub.queueing import enqueue_redub
from voxforge_core.jobs.kinds.dub.review import merge_speaker, redub_pending, requeue
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore

__all__ = ["cmd_dubs"]


def _describe(row: Dub) -> dict[str, object]:
    return {
        "id": row.id,
        "source": row.source_label,
        "target_language": row.target_language,
        "segments": len(row.segments),
        "track_version": row.track_version,
        "export_stale": row.export_stale,
        "output_path": row.output_path,
    }


def cmd_dubs(context: Context, args: argparse.Namespace) -> int:
    """List, show or re-dub projects."""
    reporter = context.reporter
    db = context.database()
    store = JobStore(db)  # type: ignore[arg-type]

    if args.dubs_action == "list":
        with session_scope(db) as session:  # type: ignore[arg-type]
            rows = [
                _describe(row)
                for row in session.scalars(select(Dub).order_by(Dub.created_at.desc()))
            ]
        lines = [
            f"{r['id']}  {r['source']} -> {r['target_language']}  "
            f"{r['segments']} line(s)"
            + ("  (download out of date)" if r["export_stale"] else "")
            for r in rows
        ]
        reporter.success("\n".join(lines) or "No dubs yet.", {"dubs": rows})
        return int(ExitCode.OK)

    with session_scope(db) as session:  # type: ignore[arg-type]
        row = session.get(Dub, args.dub_id)
        found = _describe(row) if row is not None else None
        has_track = row is not None and row.track_path is not None
    if found is None:
        reporter.failure(f"no dub with id {args.dub_id}", code="not_found")
        return int(ExitCode.NOT_FOUND)

    if args.dubs_action == "show":
        found["redub_pending"] = redub_pending(store, args.dub_id)
        state = (
            "re-dubbing"
            if found["redub_pending"]
            else "download out of date"
            if found["export_stale"]
            else "current"
        )
        reporter.success(
            f"{found['source']} -> {found['target_language']}: {state}, "
            f"track version {found['track_version']}",
            found,
        )
        return int(ExitCode.OK)

    if args.dubs_action == "speakers":
        summaries = speaker_summaries(db, args.dub_id)  # type: ignore[arg-type]
        rows = [
            {
                "speaker": s.speaker,
                "lines": s.lines,
                "speech_s": s.speech_s,
                "sample": [s.sample_start_s, s.sample_end_s],
                "voice_profile_id": s.voice_profile_id,
            }
            for s in summaries
        ]
        text = [
            f"{r['speaker']}  {r['lines']} line(s), {r['speech_s']:.1f} s"
            + (f", voice {r['voice_profile_id']}" if r["voice_profile_id"] else "")
            for r in rows
        ]
        reporter.success("\n".join(text) or "No lines yet.", {"speakers": rows})
        return int(ExitCode.OK)

    if args.dubs_action == "merge-speaker":
        try:
            moved = merge_speaker(db, args.dub_id, args.speaker, args.into)  # type: ignore[arg-type]
        except LookupError as error:
            reporter.failure(str(error), code="not_found")
            return int(ExitCode.NOT_FOUND)
        except ValueError as error:
            reporter.failure(str(error), code="policy")
            return int(ExitCode.POLICY)
        job_id = requeue(db, store, args.dub_id)  # type: ignore[arg-type]
        reporter.success(
            f"Merged {args.speaker} into {args.into}: {moved} line(s) moved"
            + (f"; re-dub queued (job {job_id[:12]})." if job_id else "."),
            {"lines_moved": moved, "redub_job_id": job_id},
        )
        return int(ExitCode.OK)

    if not has_track:
        reporter.failure(
            "this dub has no voice track yet: its first run has not finished, "
            "or it has no voice",
            code="policy",
        )
        return int(ExitCode.POLICY)
    job_id = enqueue_redub(store, args.dub_id)
    data: dict[str, object] = {"dub_id": args.dub_id, "job_id": job_id}
    if not args.wait:
        reporter.success(f"Queued re-dub (job {job_id[:12]}).", data)
        return int(ExitCode.OK)
    job = wait_for(store, job_id, on_stage=lambda name: reporter.note(f"… {name}"))
    if job.state is not JobState.SUCCEEDED:
        reporter.failure(
            job.error or f"the re-dub was {job.state.value}", code="failed"
        )
        return int(ExitCode.FAILURE)
    result = job.result or {}
    data.update(result)
    reporter.success(
        f"Re-dubbed {len(result.get('refitted', []))} line(s) in "
        f"{float(result.get('elapsed_s', 0.0)):.2f} s; the export follows.",
        data,
    )
    return int(ExitCode.OK)
