"""Spawning the worker and making sure it does not outlive us.

The same shape as :class:`voxforge_core.engines.supervisor.EngineProcess`, on
purpose: ADR-015 chose a separate worker process partly because there was
already one mechanism for supervising one, and adding a second would be two
things to understand instead of one.

What is different is that there is no request/response protocol here. The
backend does not tell the worker what to do -- the job store does that. The
pipe exists solely to bound the worker's lifetime, which is why it is never
written to.
"""

from __future__ import annotations

import os
import subprocess
import threading
from collections import deque
from contextlib import suppress
from pathlib import Path

__all__ = ["WorkerProcess", "WorkerStartError"]

#: stderr lines kept for diagnostics. A worker's traceback is the only thing
#: that explains a job that failed inside a stage the API never saw.
_STDERR_LINES = 200

#: Read by the worker's entry point. Set only when the backend is holding its
#: stdin, so a developer running the worker by hand does not have it exit the
#: moment their terminal sends EOF.
EXIT_ON_PARENT_EOF = "VOXFORGE_EXIT_ON_PARENT_EOF"


class WorkerStartError(RuntimeError):
    """The worker could not be spawned. Says what to do about it."""


class WorkerProcess:
    """One worker process, owned by whoever started it."""

    def __init__(self, executable: Path, *, env: dict[str, str] | None = None) -> None:
        """Supervise the worker binary at ``executable``.

        A path to the entry point inside the app-owned venv, not ``uv run``.
        M0 learned that the hard way: ``uv run`` makes Python a *grandchild*,
        so terminating the child leaves the interpreter running and the port
        held.
        """
        self.executable = executable
        self.env = env or {}
        self._process: subprocess.Popen[str] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_LINES)

    @property
    def running(self) -> bool:
        """Whether the worker exists and has not exited."""
        return self._process is not None and self._process.poll() is None

    @property
    def pid(self) -> int | None:
        """The worker's process id, or None when it is not running."""
        return self._process.pid if self._process is not None else None

    @property
    def stderr_tail(self) -> str:
        """The worker's most recent stderr output, bounded."""
        return "\n".join(self._stderr_tail)

    def start(self) -> None:
        """Spawn the worker. Idempotent while it is alive."""
        if self.running:
            return

        if not self.executable.is_file():
            raise WorkerStartError(
                f"worker not found at {self.executable}. "
                "Run `bash scripts/bootstrap.sh` to create the environment."
            )

        environment = {**os.environ, **self.env, EXIT_ON_PARENT_EOF: "1"}

        # An argv vector, never a shell string (spec §7). stdin is a pipe we
        # hold open and never write to: closing it -- by exiting, by crashing,
        # or by being killed with a signal that runs no cleanup code -- is what
        # tells the worker to stop.
        self._process = subprocess.Popen(  # noqa: S603
            [str(self.executable)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=environment,
        )

        self._stderr_tail.clear()
        threading.Thread(
            target=self._drain_stderr, name="worker-stderr", daemon=True
        ).start()

    def _drain_stderr(self) -> None:
        """Keep the worker's stderr moving.

        Left unread, a full pipe blocks the worker mid-write. That presents as
        a job that stopped making progress rather than as an error, which is
        the hardest kind of fault to attribute.
        """
        process = self._process
        if process is None or process.stderr is None:
            return
        for line in process.stderr:
            self._stderr_tail.append(line.rstrip("\n"))

    def stop(self, *, timeout: float = 10.0) -> None:
        """Close the pipe, wait, then insist.

        Closing stdin first rather than signalling immediately: it lets the
        worker finish the item it is on and leave a consistent checkpoint,
        which is the difference between resuming one item back and resuming a
        whole stage back. The escalation exists because a worker wedged inside
        an engine call cannot honour anything politer.
        """
        process = self._process
        if process is None:
            return

        if process.poll() is None:
            if process.stdin is not None:
                with suppress(OSError):
                    process.stdin.close()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)

        self._discard()

    def _discard(self) -> None:
        """Drop the handle, closing its pipes.

        Without this each restart leaks descriptors, and a worker that crashes
        repeatedly eventually exhausts the limit -- reported as "too many open
        files" from somewhere with no connection to the cause.
        """
        process = self._process
        self._process = None
        if process is None:
            return
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                with suppress(OSError):
                    stream.close()

    def __enter__(self) -> WorkerProcess:
        """Start the worker on entry."""
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop the worker on exit, however the block ended."""
        self.stop()
