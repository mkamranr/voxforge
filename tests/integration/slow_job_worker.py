"""A worker whose job is slow enough to interrupt.

Run as a subprocess by test_kill_and_resume.py. It uses the real
:class:`WorkerLoop` over the real job store; only the job *kind* is invented,
because what is under test is the resume machinery rather than any engine.

Each item writes a marker file before the counter advances -- the same order
the synthesis job uses, and the reason a crash costs one item rather than a
stage.

It also *appends* one line to a work log every time an item is genuinely
performed. Counting markers cannot detect repeated work, because redoing an
item rewrites the same filename: the first version of this asserted on marker
count and passed with resume switched off entirely. The append-only log is
what makes "no item was done twice" a measurement rather than a hope.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.checkpoints import durable_text, stage_address
from voxforge_core.jobs.definitions import (
    JobContext,
    JobDefinition,
    JobRegistry,
    StageDefinition,
)
from voxforge_core.jobs.store import JobStore
from voxforge_worker.loop import WorkerLoop

KIND = "slow"
ITEMS = 6
#: Long enough that the test can reliably kill the worker mid-stage, short
#: enough that the suite is not slow. The test waits for observed progress
#: rather than for a duration, so this only bounds the wait.
ITEM_SECONDS = 0.35


def _markers(context: JobContext) -> Path:
    return context.data_dir / "markers"


def _record_work(context: JobContext, index: int) -> None:
    """Append one line per item actually performed.

    Append rather than write, and fsync rather than trust the page cache: this
    file is read after a SIGKILL, so anything still buffered is anything lost.
    """
    log = context.data_dir / "work.log"
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"{index}\n")
        handle.flush()
        os.fsync(handle.fileno())


def _prepare(context: JobContext, _previous: Mapping[str, Any]) -> dict[str, Any]:
    """Cheap first stage. Must be skipped on resume, not repeated."""
    marker = _markers(context) / "prepared"
    durable_text(marker, "done")
    return {"items": ITEMS}


def _work(context: JobContext, previous: Mapping[str, Any]) -> dict[str, Any]:
    """The slow stage: one marker per item, written before the counter moves."""
    total = int(previous["items"])
    context.declare_items(total)
    directory = _markers(context)

    for index in range(total):
        context.check_cancelled()
        marker = directory / f"item-{index:03d}"
        if marker.is_file():
            # Done by an earlier attempt. This branch is the resume.
            context.progress(index + 1, message=f"reused {index}")
            continue

        time.sleep(ITEM_SECONDS)
        _record_work(context, index)
        durable_text(marker, "done")
        # Written before the counter, so a crash between them costs the item
        # again rather than skipping it.
        context.progress(index + 1, message=f"item {index}")

    return {"completed": total}


def _prepare_address(context: JobContext, _previous: Mapping[str, Any]) -> str:
    return stage_address(
        job_kind=KIND, stage_name="prepare", inputs=dict(context.request)
    )


def build() -> JobRegistry:
    """A registry holding only the slow kind."""
    registry = JobRegistry()
    registry.register(
        JobDefinition(
            kind=KIND,
            stages=(
                StageDefinition("prepare", _prepare, address=_prepare_address),
                StageDefinition("work", _work),
            ),
        )
    )
    return registry


def main() -> int:
    """Run until the parent closes stdin or the job finishes."""
    settings = Settings(_env_file=None, data_dir=Path(os.environ["VOXFORGE_DATA_DIR"]))
    settings.ensure_data_dirs()

    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)

    loop = WorkerLoop(JobStore(engine), build(), settings.data_dir)
    print("ready", flush=True)
    loop.run_once()
    return 0


if __name__ == "__main__":
    sys.exit(main())
