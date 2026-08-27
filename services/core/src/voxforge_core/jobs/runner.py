"""Executing one job's stages, with resume and cancellation.

This is where ADR-016's checkpoint machinery becomes behaviour: each stage is
addressed, skipped if its address already matches a completed run, and marked
complete only after its output is stored. Nothing here spawns a process -- the
runner is called *by* the worker and is deliberately usable without one, so the
resume logic can be tested by killing nothing at all.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from voxforge_core.jobs.definitions import (
    JobCancelled,
    JobContext,
    JobDefinition,
    StageDefinition,
)
from voxforge_core.jobs.records import StageRecord
from voxforge_core.jobs.state import StageState
from voxforge_core.telemetry import metrics
from voxforge_core.telemetry.spans import span

__all__ = ["StageFailed", "run_job"]

logger = logging.getLogger("voxforge.jobs")


class StageFailed(RuntimeError):
    """A stage raised. Names which one, because "the job failed" does not."""

    def __init__(self, stage: str, position: int, cause: BaseException) -> None:
        """Keep the original exception as the cause for the traceback."""
        super().__init__(f"stage {position} ({stage}) failed: {cause}")
        self.stage = stage
        self.position = position


def run_job(context: JobContext, definition: JobDefinition) -> dict[str, Any]:
    """Run every stage in order and return the last one's output.

    Raises:
        JobCancelled: the user asked for this to stop.
        StageFailed: a stage raised; the store already records which.
    """
    previous: Mapping[str, Any] = {}

    for position, stage in enumerate(definition.stages):
        context.position = position
        previous = _run_stage(context, stage, position, previous)

    return dict(previous)


def _run_stage(
    context: JobContext,
    stage: StageDefinition,
    position: int,
    previous: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Run one stage, or skip it if its checkpoint says it is already done."""
    # Checked before the address is computed: addressing can be expensive
    # (hashing a file), and a cancelled job should not pay for it.
    context.check_cancelled()

    address = stage.address(context, previous) if stage.address else None

    record: StageRecord = context.store.stages.begin(
        context.job_id,
        position,
        checkpoint_hash=address,
        items_total=stage.items_total,
    )

    if record.state in {StageState.SUCCEEDED, StageState.SKIPPED}:
        # Resumed past. The stored output stands in for a run that already
        # happened against these exact inputs.
        logger.info("job %s: stage %s reused", context.job_id, stage.name)
        return record.output

    started = time.monotonic()
    try:
        with span(
            f"stage.{stage.name}",
            **{"job.id": context.job_id, "job.kind": context.kind},
        ):
            output = stage.run(context, previous)
    except JobCancelled:
        # Not a failure. Left RUNNING for the caller to resolve, because only
        # it knows whether every subprocess is actually dead yet.
        raise
    except Exception as error:
        # A stage that blew up *because* something killed its engine on our
        # behalf is a cancellation, not a failure. Without this check the user
        # presses Cancel and gets a job marked failed with an engine crash
        # attached -- technically what happened, and the wrong answer to give
        # someone who asked for it to stop.
        if context.is_cancelled():
            raise JobCancelled(context.job_id) from error

        # The stage is marked failed here rather than by the caller, so the
        # timeline records *which* stage broke even if the caller then crashes
        # trying to report it.
        context.store.stages.fail(context.job_id, position, f"{error!r}")
        raise StageFailed(stage.name, position, error) from error

    # Recorded after the work, before the state change, so a stage that fails
    # to be marked complete has still had its cost measured.
    metrics.observe_stage(context.kind, stage.name, time.monotonic() - started)
    context.store.stages.complete(context.job_id, position, output)
    return output
