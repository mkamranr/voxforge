"""Worker entry point.

Two responsibilities beyond starting the loop, both about dying correctly:

- **The parent-death pipe.** M0 found that a Rust ``Drop`` does not run when
  the process is signalled, so the backend holds this process's stdin open and
  never writes to it. When the backend goes -- cleanly, by ``kill -9``, or with
  the machine -- the pipe closes, the read below returns EOF, and this process
  stops. ADR-015 extends the same mechanism one level further down, to engines.
- **Signals.** SIGTERM and SIGINT set the stop flag rather than killing the
  process outright, so the job in flight can finish the item it is on and leave
  a consistent checkpoint behind.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path
from types import FrameType

import voxforge_core.db.jobs  # noqa: F401 - registers the tables on Base
from voxforge_core.config import get_settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.store import JobStore
from voxforge_core.runtime import build_engine_services
from voxforge_worker.loop import WorkerLoop
from voxforge_worker.registry import build_registry

__all__ = ["main"]

#: Set by the backend when it is holding this process's stdin. Absent when a
#: developer runs the worker by hand, where reading stdin would consume the
#: terminal and exiting on EOF would be wrong.
EXIT_ON_PARENT_EOF = "VOXFORGE_EXIT_ON_PARENT_EOF"


def _watch_parent(stop: threading.Event) -> None:
    """Set ``stop`` when the parent's end of stdin closes.

    A blocking read on a daemon thread. The read returns empty exactly once,
    when the write end is gone, which is the signal that there is no longer
    anyone to report to.
    """
    try:
        while sys.stdin.readline():
            # The backend never writes here. Anything arriving is ignored
            # rather than parsed: this is a lifetime pipe, not a channel, and
            # giving it a second job would make its failure modes ambiguous.
            continue
    except (OSError, ValueError):
        pass
    stop.set()


def main(argv: list[str] | None = None) -> int:
    """Run the worker until its parent or a signal says to stop."""
    parser = argparse.ArgumentParser(prog="voxforge-worker", description=__doc__)
    parser.add_argument(
        "--once",
        action="store_true",
        help="claim and run at most one job, then exit (for tests and debugging)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    settings = get_settings()
    settings.ensure_data_dirs()

    engine = create_database_engine(settings.database_path)
    # The backend normally creates the schema first, but the worker must not
    # depend on having been started second: against a fresh data directory it
    # would otherwise die on its first query with "no such table: job", which
    # reads as a broken install rather than an ordering problem. Idempotent,
    # and Alembic still owns migrations -- this only covers a database that has
    # never had any run.
    Base.metadata.create_all(engine)
    store = JobStore(engine)

    # One database engine, shared. Opening a second pool against the same
    # SQLite file works but doubles the writers contending for its lock.
    services = build_engine_services(settings, db=engine)
    registry: JobRegistry = build_registry(services)

    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    if os.environ.get(EXIT_ON_PARENT_EOF) == "1":
        threading.Thread(
            target=_watch_parent, args=(stop,), name="parent-watch", daemon=True
        ).start()

    loop = WorkerLoop(
        store,
        registry,
        Path(settings.data_dir),
        should_stop=stop.is_set,
        # How a cancel reaches an engine the loop is blocked on. The engines
        # restart lazily on the next job, so stopping them is cheap.
        stop_engines=services.close,
    )

    try:
        if args.once:
            loop.run_once()
        else:
            loop.run_forever()
    finally:
        # Ask the engines to stop rather than leaving them to the parent-death
        # pipe. The pipe is the guarantee; this is the courtesy, and it gives
        # an engine the chance to release whatever it was holding.
        services.close()

    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main())
