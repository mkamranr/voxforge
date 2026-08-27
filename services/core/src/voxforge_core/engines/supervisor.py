"""Spawning engines and keeping them alive.

ADR-011: a crashing engine must not take down the backend. The supervisor turns
a dead subprocess into a reported error with the engine's stderr attached,
which is the difference between a diagnosable failure and a timeout.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Any

from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import (
    Method,
    Request,
    Response,
    decode_response,
    encode_request,
)

__all__ = ["EngineCrashError", "EngineProcess", "EngineTimeoutError"]

#: stderr lines kept for diagnostics. Enough to carry a traceback, bounded so a
#: chatty engine cannot grow the backend's memory without limit.
_STDERR_LINES = 200


class EngineCrashError(RuntimeError):
    """The engine process died. Carries whatever it said on the way out."""

    def __init__(self, engine_id: str, stderr: str, returncode: int | None) -> None:
        """Attach the engine's own output, which is usually the real error."""
        detail = stderr.strip() or "(no output on stderr)"
        super().__init__(
            f"engine '{engine_id}' exited with code {returncode}.\n{detail}"
        )
        self.engine_id = engine_id
        self.stderr = stderr
        self.returncode = returncode


class EngineTimeoutError(TimeoutError):
    """The engine did not answer in time."""

    def __init__(self, engine_id: str, method: str, seconds: float) -> None:
        """Name the method, because "the engine timed out" is not diagnosable."""
        super().__init__(
            f"engine '{engine_id}' did not answer '{method}' within {seconds:g}s"
        )
        self.engine_id = engine_id
        self.method = method


class EngineProcess:
    """One running engine, addressed by request and response."""

    def __init__(
        self,
        manifest: EngineManifest,
        *,
        repo_root: Path,
        default_timeout: float = 120.0,
    ) -> None:
        """Prepare a supervisor. The process is not started until `start`."""
        self.manifest = manifest
        self.repo_root = repo_root
        self.default_timeout = default_timeout

        self._process: subprocess.Popen[str] | None = None
        self._next_id = 0
        self._lock = threading.Lock()
        self._stderr_tail: deque[str] = deque(maxlen=_STDERR_LINES)
        self._stderr_thread: threading.Thread | None = None

    # -- lifecycle ------------------------------------------------------------

    @property
    def running(self) -> bool:
        """Whether a process exists and has not exited."""
        return self._process is not None and self._process.poll() is None

    def _interpreter(self) -> Path:
        raw = Path(self.manifest.interpreter)
        return raw if raw.is_absolute() else self.repo_root / raw

    def start(self) -> None:
        """Spawn the engine. Idempotent while it is alive."""
        if self.running:
            return

        interpreter = self._interpreter()
        if not interpreter.is_file():
            raise EngineCrashError(
                self.manifest.id,
                f"interpreter not found at {interpreter}. "
                f"Run `bash scripts/bootstrap.sh` to create engine environments.",
                None,
            )

        # An argv vector, never a shell string (spec §7).
        self._process = subprocess.Popen(  # noqa: S603
            [str(interpreter), "-m", self.manifest.worker_module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(self.manifest.source_dir),
        )

        # Drained on a thread. Left unread, a full stderr pipe blocks the engine
        # mid-write and presents as a hang rather than as an error.
        self._stderr_tail.clear()
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            name=f"engine-{self.manifest.id}-stderr",
            daemon=True,
        )
        self._stderr_thread.start()

    def _drain_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        for line in process.stderr:
            self._stderr_tail.append(line.rstrip("\n"))

    @property
    def stderr_tail(self) -> str:
        """The engine's most recent stderr output, bounded."""
        return "\n".join(self._stderr_tail)

    def _discard_process(self) -> None:
        """Drop a dead or wedged process, closing its pipes first.

        Setting ``_process = None`` without this leaks three file descriptors
        per failure. An engine that crashes repeatedly would then exhaust the
        process's descriptor limit, and the symptom -- "too many open files"
        from somewhere unrelated -- points nowhere near the cause.
        """
        process = self._process
        self._process = None
        if process is None:
            return
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                with suppress(OSError):
                    stream.close()

    def stop(self, *, timeout: float = 5.0) -> None:
        """Ask the engine to exit, then insist.

        The polite request first so it can release GPU memory and flush; the
        kill after, because an engine that ignores shutdown must not keep the
        application open.
        """
        process = self._process
        if process is None:
            return

        if process.poll() is None:
            # Best effort: an engine that has already died cannot be asked
            # politely, and the kill below covers it.
            with suppress(OSError):
                self._send(Request(self._allocate_id(), Method.SHUTDOWN))

            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=timeout)

        self._discard_process()

    def __enter__(self) -> EngineProcess:
        """Start the engine on entry."""
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        """Stop the engine on exit, however the block ended."""
        self.stop()

    # -- calling --------------------------------------------------------------

    def _allocate_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _send(self, request: Request) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise EngineCrashError(self.manifest.id, self.stderr_tail, None)
        process.stdin.write(encode_request(request))
        process.stdin.flush()

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Response:
        """Send a request and wait for its reply.

        Serialised with a lock: the protocol is one request at a time per
        process, and interleaving two callers' writes would corrupt both.

        Raises:
            EngineCrashError: the process died, with its stderr attached.
            EngineTimeoutError: no reply within the deadline.
        """
        if method not in Method.ALL:
            raise ValueError(f"unknown method: {method}")

        deadline = timeout if timeout is not None else self.default_timeout

        with self._lock:
            if not self.running:
                self.start()

            request = Request(self._allocate_id(), method, params or {})
            self._send(request)
            return self._await_reply(request, deadline)

    def _await_reply(self, request: Request, deadline: float) -> Response:
        process = self._process
        if process is None or process.stdout is None:
            raise EngineCrashError(self.manifest.id, self.stderr_tail, None)

        line_holder: list[str] = []

        def read_one() -> None:
            line = process.stdout.readline() if process.stdout else ""
            line_holder.append(line)

        reader = threading.Thread(target=read_one, daemon=True)
        reader.start()
        reader.join(deadline)

        if reader.is_alive():
            # The engine is wedged rather than dead. Kill it, so the next call
            # gets a fresh process instead of queueing behind this one forever.
            process.kill()
            process.wait(timeout=5)
            self._discard_process()
            raise EngineTimeoutError(self.manifest.id, request.method, deadline)

        line = line_holder[0] if line_holder else ""
        if line == "":
            process.wait(timeout=5)
            returncode = process.poll()
            # Read the tail before discarding: closing stderr ends the drain
            # thread, and the engine's last words are usually the whole
            # explanation.
            stderr = self.stderr_tail
            self._discard_process()
            raise EngineCrashError(self.manifest.id, stderr, returncode)

        response = decode_response(line)
        if response.id != request.id and response.id != -1:
            return Response(
                id=request.id,
                ok=False,
                error_code="protocol_desync",
                error_message=(
                    f"expected a reply to request {request.id}, got {response.id}"
                ),
            )
        return response

    # -- convenience ----------------------------------------------------------

    def ping(self, *, timeout: float = 10.0) -> bool:
        """Whether the engine is up and answering."""
        try:
            return self.call(Method.PING, timeout=timeout).ok
        except (EngineCrashError, EngineTimeoutError):
            return False

    def wait_until_ready(self, *, timeout: float = 30.0) -> bool:
        """Poll until the engine answers, or the deadline passes."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.ping(timeout=2.0):
                return True
            time.sleep(0.2)
        return False
