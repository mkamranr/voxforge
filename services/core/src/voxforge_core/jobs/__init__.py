"""Durable jobs: a queue, a state machine, checkpoints, and an event log.

See docs/decisions/ADR-015-worker-process.md and ADR-016-job-store.md.

**This package deliberately re-exports nothing.** The schema in
``voxforge_core.db.jobs`` needs :mod:`voxforge_core.jobs.state` to render its
check constraints, and importing any submodule of a package first runs its
``__init__`` -- so a convenience re-export of :class:`JobStore` here would make
``db.jobs -> jobs.state -> jobs/__init__ -> jobs.store -> db.jobs`` a cycle,
and the failure would surface as an ImportError from whichever module happened
to be imported first.

Import submodules directly::

    from voxforge_core.jobs.store import JobStore
    from voxforge_core.jobs.state import JobState
"""
