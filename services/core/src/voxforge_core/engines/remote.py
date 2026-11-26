"""An engine reached through a gateway, shaped like a local subprocess.

ADR-018: in the container runtime each engine runs behind
``voxforge_engine_gateway`` in its own container. The supervisor in
:mod:`voxforge_core.engines.supervisor` was written against
``subprocess.Popen`` -- stdin, stdout, stderr, ``poll``, ``wait``, ``kill`` --
and its crash, timeout, and desync handling is tested against exactly that
shape. Presenting a connection with the same shape keeps all of it, rather
than writing a second supervisor whose failure handling has never been
exercised.

The gateway multiplexes the engine's stderr and exit code onto the socket with
control-character prefixes that no JSON line can start with. The constants
below must match ``voxforge_engine_gateway.framing``; a test compares them.
"""

from __future__ import annotations

import queue
import socket
import subprocess
import threading
from collections.abc import Iterator
from contextlib import suppress
from typing import Final

__all__ = [
    "EXIT_PREFIX",
    "KILL_LINE",
    "STDERR_PREFIX",
    "RemoteProcess",
    "parse_endpoint",
]

STDERR_PREFIX: Final[bytes] = b"\x1e"
EXIT_PREFIX: Final[bytes] = b"\x1f"
KILL_LINE: Final[bytes] = b"\x18\n"

#: Return code reported when the connection ended without an exit line --
#: the gateway, its container, or the network went away rather than the engine.
LOST_CONNECTION: Final[int] = -1

_END = object()


def parse_endpoint(endpoint: str) -> tuple[str, int]:
    """Split ``host:port``. Raises ``ValueError`` naming what was wrong."""
    host, sep, port_text = endpoint.rpartition(":")
    if not sep or not host:
        raise ValueError(f"engine endpoint must be host:port, got {endpoint!r}")
    try:
        port = int(port_text)
    except ValueError:
        raise ValueError(
            f"engine endpoint port is not a number: {endpoint!r}"
        ) from None
    if not 0 < port < 65536:
        raise ValueError(f"engine endpoint port out of range: {endpoint!r}")
    return host, port


class _LineQueue:
    """A text stream fed by the demultiplexer, readable like a pipe."""

    def __init__(self) -> None:
        self._lines: queue.Queue[object] = queue.Queue()
        self._ended = False

    def put(self, line: str) -> None:
        self._lines.put(line)

    def end(self) -> None:
        self._lines.put(_END)

    def readline(self) -> str:
        """The next line, or ``""`` at EOF -- the same contract as a pipe."""
        if self._ended:
            return ""
        item = self._lines.get()
        if item is _END:
            self._ended = True
            return ""
        return item if isinstance(item, str) else ""

    def __iter__(self) -> Iterator[str]:
        while line := self.readline():
            yield line

    def close(self) -> None:
        """Unblock any reader. Closing a pipe does the same."""
        self.end()


class _SocketWriter:
    """The engine's stdin, as the supervisor sees it."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._closed = False

    def write(self, text: str) -> int:
        if self._closed:
            raise ValueError("write to closed engine connection")
        data = text.encode("utf-8")
        self._sock.sendall(data)
        return len(text)

    def flush(self) -> None:
        """Nothing is buffered; ``sendall`` has already written it."""

    def close(self) -> None:
        """Half-close, so the gateway sees EOF on the engine's stdin."""
        if self._closed:
            return
        self._closed = True
        with suppress(OSError):
            self._sock.shutdown(socket.SHUT_WR)


class RemoteProcess:
    """A connection to a gateway, presented as a ``Popen``."""

    def __init__(self, endpoint: str, *, connect_timeout: float = 10.0) -> None:
        """Connect. Raises ``OSError`` if the gateway is unreachable."""
        host, port = parse_endpoint(endpoint)
        self.endpoint = endpoint
        self._sock = socket.create_connection((host, port), timeout=connect_timeout)
        # Blocking from here on: deadlines are the supervisor's business, and
        # it enforces them with a reader thread exactly as for a local process.
        self._sock.settimeout(None)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        self.stdin = _SocketWriter(self._sock)
        self.stdout = _LineQueue()
        self.stderr = _LineQueue()
        self.returncode: int | None = None
        self._finished = threading.Event()

        self._reader = threading.Thread(
            target=self._demultiplex, name=f"engine-remote-{endpoint}", daemon=True
        )
        self._reader.start()

    def _demultiplex(self) -> None:
        returncode: int | None = None
        try:
            for raw in self._sock.makefile("rb"):
                if raw.startswith(STDERR_PREFIX):
                    self.stderr.put(_text(raw[len(STDERR_PREFIX) :]))
                elif raw.startswith(EXIT_PREFIX):
                    try:
                        returncode = int(raw[len(EXIT_PREFIX) :].strip())
                    except ValueError:
                        returncode = LOST_CONNECTION
                else:
                    self.stdout.put(_text(raw))
        except (OSError, ValueError):
            pass
        finally:
            self.returncode = LOST_CONNECTION if returncode is None else returncode
            # stderr first: the supervisor reads stderr after it sees stdout
            # end, and the explanation must already be there when it looks.
            self.stderr.end()
            self.stdout.end()
            self._finished.set()

    def poll(self) -> int | None:
        """``None`` while connected, otherwise the engine's return code."""
        return self.returncode if self._finished.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        """Block until the session ends. Mirrors ``Popen.wait``."""
        if not self._finished.wait(timeout):
            raise subprocess.TimeoutExpired(self.endpoint, timeout or 0.0)
        return LOST_CONNECTION if self.returncode is None else self.returncode

    def kill(self) -> None:
        """Have the gateway kill the engine now, then drop the connection."""
        with suppress(OSError):
            self._sock.sendall(KILL_LINE)
        self.close()

    def terminate(self) -> None:
        """No gentler signal crosses the socket; same as ``kill``."""
        self.kill()

    def close(self) -> None:
        """Release the socket. The gateway treats this as the client leaving."""
        with suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        with suppress(OSError):
            self._sock.close()


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")
