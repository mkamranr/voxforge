"""One engine process per connection.

The gateway is how an engine container turns ADR-011's stdin/stdout engine
into something the backend can reach over a network (ADR-018). It changes
nothing about the engine: each accepted connection spawns the engine module
exactly as the host supervisor would, and pipes the socket to it.

The connection *is* the engine's lifetime. When the client goes away --
cleanly, because the backend was killed, or because the network dropped -- the
engine's stdin is closed and, after a grace period, the engine is killed. That
is the parent-death pipe from M0 carried across a socket, and it is why a
SIGKILLed backend still leaves no engine running in any container.
"""

from __future__ import annotations

import io
import logging
import socket
import socketserver
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from voxforge_engine_gateway.framing import (
    HEALTH_PROBE,
    HEALTH_REPLY,
    KILL_LINE,
    STDERR_PREFIX,
    exit_line,
)

__all__ = ["BUSY_EXIT_CODE", "GatewayConfig", "GatewayServer"]

logger = logging.getLogger("voxforge.gateway")

#: Reported when a connection is refused because every session slot is taken.
#: EX_TEMPFAIL from sysexits.h: try again later.
BUSY_EXIT_CODE = 75


@dataclass(frozen=True)
class GatewayConfig:
    """What to run per connection, and how many at once."""

    #: argv for the engine, e.g. ``[sys.executable, "-m", "voxforge_engine_piper"]``.
    argv: tuple[str, ...]
    cwd: Path | None = None
    #: Two by default: the backend and its worker each hold an engine handle
    #: (ADR-015). A third connection is almost certainly a leak, and loading a
    #: third copy of a model is how a container gets OOM-killed.
    max_sessions: int = 2
    #: How long an engine gets to exit by itself once its client has gone.
    grace_seconds: float = 5.0


class _Session:
    """One connection and the engine process behind it."""

    def __init__(
        self,
        sock: socket.socket,
        config: GatewayConfig,
        release: Callable[[], None] = lambda: None,
    ) -> None:
        self.sock = sock
        self.config = config
        self.send_lock = threading.Lock()
        self._release = release
        self._released = False
        self._release_lock = threading.Lock()

    def release(self) -> None:
        """Give the session slot back. Idempotent."""
        with self._release_lock:
            if self._released:
                return
            self._released = True
        self._release()

    def send(self, data: bytes) -> None:
        """Write to the client. Serialised: three threads share the socket."""
        with self.send_lock, suppress(OSError):
            self.sock.sendall(data)

    def run(self, first_line: bytes, reader: io.BufferedIOBase) -> None:
        """Spawn the engine and pump bytes until either side goes away."""
        # An argv vector, never a shell string (spec §7).
        child = subprocess.Popen(  # noqa: S603
            list(self.config.argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(self.config.cwd) if self.config.cwd else None,
        )
        if child.stdin is None or child.stdout is None or child.stderr is None:
            # Unreachable with PIPE for all three; checked so the types say so.
            child.kill()
            raise RuntimeError("engine started without its pipes")

        pumps = [
            threading.Thread(target=self._pump_stdout, args=(child.stdout,)),
            threading.Thread(target=self._pump_stderr, args=(child.stderr,)),
        ]
        for pump in pumps:
            pump.daemon = True
            pump.start()

        watcher = threading.Thread(
            target=self._announce_exit, args=(child, pumps), daemon=True
        )
        watcher.start()

        self._forward_requests(child, first_line, reader)

        # The client has gone. Close the engine's stdin, which every engine
        # treats as "exit now", then insist if it does not listen.
        with suppress(OSError):
            child.stdin.close()
        try:
            child.wait(timeout=self.config.grace_seconds)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        watcher.join(timeout=self.config.grace_seconds)
        # The pumps have reached EOF by now. Closing the pipes ourselves rather
        # than leaving them to the garbage collector: a gateway that serves a
        # restart loop would otherwise leak two descriptors per session.
        for stream in (child.stdout, child.stderr):
            with suppress(OSError):
                stream.close()

    def _forward_requests(
        self,
        child: subprocess.Popen[bytes],
        first_line: bytes,
        reader: io.BufferedIOBase,
    ) -> None:
        """Client → engine stdin, until the client closes or asks for a kill."""
        if child.stdin is None:
            return
        line = first_line
        try:
            while line:
                if line == KILL_LINE:
                    child.kill()
                    return
                child.stdin.write(line)
                child.stdin.flush()
                line = reader.readline()
        except (OSError, ValueError):
            # Either the client vanished or the engine did. Both end the
            # session the same way.
            return

    def _pump_stdout(self, stream: IO[bytes]) -> None:
        for line in stream:
            self.send(line)

    def _pump_stderr(self, stream: IO[bytes]) -> None:
        for line in stream:
            # Also to the gateway's own stderr, so `docker compose logs` shows
            # what the engine said even when no client was listening.
            with suppress(OSError):
                sys.stderr.buffer.write(line)
                sys.stderr.buffer.flush()
            self.send(STDERR_PREFIX + line.rstrip(b"\r\n") + b"\n")

    def _announce_exit(
        self, child: subprocess.Popen[bytes], pumps: Sequence[threading.Thread]
    ) -> None:
        """Report the exit code after everything the engine wrote, then hang up.

        The pumps are joined first so the exit line is always last: a client
        that sees it knows it has every byte of output, including the stderr
        that explains the exit.
        """
        returncode = child.wait()
        for pump in pumps:
            pump.join()
        # Released *before* the exit line goes out. A client that restarts its
        # engine as soon as it sees one exit must find the slot free, or a
        # crash would be followed by a spurious "all sessions in use".
        self.release()
        self.send(exit_line(returncode))
        with suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)


class _Handler(socketserver.StreamRequestHandler):
    server: GatewayServer

    def handle(self) -> None:
        # The first line is read before anything is spawned, so a health probe
        # costs a socket and nothing else.
        try:
            first_line = self.rfile.readline()
        except OSError:
            return
        if not first_line:
            return
        if first_line == HEALTH_PROBE:
            with suppress(OSError):
                self.wfile.write(HEALTH_REPLY)
            return

        slots = self.server.slots
        if not slots.acquire(blocking=False):
            session = _Session(self.request, self.server.config)
            message = (
                f"gateway: all {self.server.config.max_sessions} engine sessions "
                f"are in use; refusing another"
            )
            logger.warning(message)
            session.send(STDERR_PREFIX + message.encode() + b"\n")
            session.send(exit_line(BUSY_EXIT_CODE))
            return
        session = _Session(self.request, self.server.config, release=slots.release)
        try:
            session.run(first_line, self.rfile)
        finally:
            session.release()


class GatewayServer(socketserver.ThreadingTCPServer):
    """A threaded TCP server that runs one engine per connection."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], config: GatewayConfig) -> None:
        """Bind ``address``. Port 0 picks a free port, which tests rely on."""
        if config.max_sessions < 1:
            raise ValueError("max_sessions must be at least 1")
        self.config = config
        self.slots = threading.BoundedSemaphore(config.max_sessions)
        super().__init__(address, _Handler)

    @property
    def port(self) -> int:
        """The bound port."""
        address: Any = self.server_address
        return int(address[1])
