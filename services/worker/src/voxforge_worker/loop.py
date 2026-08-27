"""Claim a job, run it, record what happened. Repeat.

Deliberately dull. Everything interesting -- addressing, resume, per-item
checkpoints -- is in :mod:`voxforge_core.jobs`, which the backend also uses and
which is testable without a process. What is left here is the loop, the
cancellation handshake, and making sure a dying worker takes its engines with
it.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from voxforge_core.jobs.definitions import JobCancelled, JobContext, JobRegistry
from voxforge_core.jobs.runner import StageFailed, run_job
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.telemetry import metrics
from voxforge_core.telemetry.spans import span

__all__ = ["WorkerLoop"]

logger = logging.getLogger("voxforge.worker")

#: How often to look for work when there is none. Long enough that an idle
#: worker is not a busy loop against SQLite, short enough that a user pressing
#: Generate does not notice. A notification channel would be better and is not
#: worth a second IPC mechanism for a quarter of a second.
IDLE_POLL_SECONDS = 0.25

#: Ceiling for the retry delay when the store itself is failing. Long enough
#: that a database which is genuinely gone is not hammered, short enough that
#: recovery is not noticeable once it comes back.
MAX_BACKOFF_SECONDS = 30.0

#: How often a running job re-reads its own cancellation flag. Every item would
#: be a query per segment; never would mean a cancel is only noticed between
#: stages, which for a long synthesis is no cancel at all.
CANCEL_POLL_SECONDS = 0.5


@dataclass
class _CancelWatch:
    """Rate-limited view of one job's cancel flag.

    A stage calls ``check_cancelled`` between every item. Hitting the database
    each time would make cancellation checking cost more than some of the items
    it guards, so the answer is cached for a fraction of a second. The cost of
    the cache is that a cancel can take up to that long to be noticed, which is
    invisible next to the time it takes to stop an engine.
    """

    store: JobStore
    job_id: str
    interval: float = CANCEL_POLL_SECONDS
    _last_checked: float = 0.0
    _cancelled: bool = False

    def __call__(self) -> bool:
        """Whether cancellation has been requested."""
        if self._cancelled:
            # Once true it stays true; asking again cannot un-cancel a job.
            return True
        now = time.monotonic()
        if now - self._last_checked < self.interval:
            return False
        self._last_checked = now
        self._cancelled = self.store.cancel_requested(self.job_id)
        return self._cancelled


class _CancelWatchdog:
    """Interrupts an engine call that cancellation cannot otherwise reach.

    A stage checks ``check_cancelled`` between items, which is enough for a
    render loop. It is not enough for a stage that is *one* long call -- an
    hour of transcription is a single blocking request to the engine, and a
    user pressing Cancel would watch nothing happen until it finished.

    So while a job runs, this polls the cancel flag on a thread and, when it
    fires, stops the engine. The blocked call then fails, and the runner turns
    that into a cancellation rather than a failure because the flag is set.
    This is the "actually kills subprocesses" half of ADR-015.
    """

    def __init__(
        self,
        store: JobStore,
        job_id: str,
        stop_engines: Callable[[], None],
        *,
        interval: float = CANCEL_POLL_SECONDS,
    ) -> None:
        """Watch ``job_id``, calling ``stop_engines`` once if it is cancelled."""
        self.store = store
        self.job_id = job_id
        self.stop_engines = stop_engines
        self.interval = interval
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.fired = False

    def __enter__(self) -> _CancelWatchdog:
        """Start watching."""
        self._thread = threading.Thread(
            target=self._watch, name=f"cancel-{self.job_id[:8]}", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop watching. The job has finished one way or another."""
        self._done.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval * 4)

    def _watch(self) -> None:
        while not self._done.wait(self.interval):
            try:
                cancelled = self.store.cancel_requested(self.job_id)
            except Exception:
                # A store hiccup must not kill an engine mid-render. Try again
                # on the next tick; the between-items check is still in play.
                logger.debug("cancel watchdog could not read the store")
                continue

            if cancelled:
                self.fired = True
                logger.info("job %s cancelled: stopping engines", self.job_id)
                try:
                    self.stop_engines()
                except Exception:
                    logger.exception("could not stop engines for %s", self.job_id)
                return


class WorkerLoop:
    """Runs queued jobs until told to stop."""

    def __init__(
        self,
        store: JobStore,
        registry: JobRegistry,
        data_dir: Path,
        *,
        should_stop: Callable[[], bool] | None = None,
        idle_poll: float = IDLE_POLL_SECONDS,
        stop_engines: Callable[[], None] | None = None,
    ) -> None:
        """Take work from ``store``, running the kinds ``registry`` knows.

        ``stop_engines`` is how a cancellation reaches a subprocess that the
        loop is currently blocked on. Without one, cancelling a stage that is a
        single long engine call only takes effect when the call returns.
        """
        self.store = store
        self.registry = registry
        self.data_dir = data_dir
        self.should_stop = should_stop or (lambda: False)
        self.idle_poll = idle_poll
        self.stop_engines = stop_engines
        self.pid = os.getpid()

    def run_forever(self) -> None:
        """Claim and run jobs until ``should_stop`` says otherwise.

        A failure inside a *job* is that job's problem and is recorded against
        it. A failure *around* one -- the store being briefly unavailable, a
        SQLite writer holding the lock longer than the busy timeout -- is not,
        and must not end the worker: the process would exit, the backend would
        see EOF, and a transient database hiccup would present as the queue
        having silently stopped. So the loop backs off and tries again.
        """
        logger.info("worker %d started", self.pid)
        backoff = self.idle_poll

        while not self.should_stop():
            try:
                worked = self.run_once()
            except Exception:
                # Exponential, capped. A store that is down stays down for a
                # while, and hammering it makes that worse.
                logger.exception("worker %d: could not take work", self.pid)
                time.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                continue

            backoff = self.idle_poll
            if not worked:
                time.sleep(self.idle_poll)

        logger.info("worker %d stopping", self.pid)

    def run_once(self) -> bool:
        """Claim one job and run it. Returns False if there was none."""
        claimed = self.store.claim_next(worker_pid=self.pid)
        if claimed is None:
            return False

        logger.info("worker %d claimed job %s (%s)", self.pid, claimed.id, claimed.kind)
        metrics.job_started(claimed.kind)
        started = time.monotonic()
        with span("job", **{"job.id": claimed.id, "job.kind": claimed.kind}):
            self._execute(claimed.id, claimed.kind, dict(claimed.request))

        final = self.store.get(claimed.id)
        metrics.job_finished(
            claimed.kind,
            final.state.value if final is not None else "unknown",
            time.monotonic() - started,
        )
        return True

    def _execute(self, job_id: str, kind: str, request: dict[str, object]) -> None:
        """Run one claimed job, converting every outcome into a stored state.

        Nothing may escape this method. An exception reaching the loop would
        leave the job RUNNING with a live worker, which recovery cannot help
        with -- it only reclaims jobs whose worker is *gone* -- so the job would
        sit there until the worker was killed.
        """
        try:
            definition = self.registry.get(kind)
        except LookupError as error:
            self.store.fail(job_id, str(error))
            return

        watch = _CancelWatch(self.store, job_id)
        context = JobContext(
            job_id=job_id,
            kind=kind,
            request=request,
            store=self.store,
            data_dir=self.data_dir,
            is_cancelled=watch,
        )

        try:
            if self.stop_engines is None:
                result = run_job(context, definition)
            else:
                with _CancelWatchdog(self.store, job_id, self.stop_engines):
                    result = run_job(context, definition)
        except JobCancelled:
            # Every engine this job started is a child of this process and has
            # been stopped by the stage unwinding. Only now is it honest to say
            # the job is cancelled -- ADR-015's "actually kills subprocesses".
            self._confirm_cancelled(job_id)
        except StageFailed as error:
            self.store.fail(job_id, str(error))
        except Exception as error:
            self.store.fail(job_id, f"unexpected worker error: {error!r}")
        else:
            self._succeed(job_id, result)

    def _confirm_cancelled(self, job_id: str) -> None:
        logger.info("job %s cancelled", job_id)
        self.store.confirm_cancelled(job_id)

    def _succeed(self, job_id: str, result: dict[str, object]) -> None:
        """Finish the job, unless a cancel arrived while it was finishing.

        The race ADR-016 declines to pretend away: the user asked to cancel,
        the job completed anyway. Recording the completion is the honest
        outcome -- the work exists -- and the store allows the transition for
        exactly this reason.
        """
        self.store.succeed(job_id, result)
        current = self.store.get(job_id)
        if current is not None and current.state is JobState.SUCCEEDED:
            logger.info("job %s succeeded", job_id)
