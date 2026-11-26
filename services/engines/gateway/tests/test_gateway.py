"""The gateway: one engine process per connection, ended with the connection.

These talk raw bytes to a real gateway on a real socket, with a tiny engine
script standing in for Piper. The supervisor-level behaviour over the same
gateway is covered in ``services/core/tests/test_engine_supervisor.py``, which
runs its whole contract suite against both transports.
"""

from __future__ import annotations

import os
import socket
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from voxforge_engine_gateway.__main__ import check
from voxforge_engine_gateway.framing import (
    EXIT_PREFIX,
    HEALTH_PROBE,
    HEALTH_REPLY,
    KILL_LINE,
    STDERR_PREFIX,
    exit_line,
    parse_exit,
)
from voxforge_engine_gateway.server import (
    BUSY_EXIT_CODE,
    GatewayConfig,
    GatewayServer,
)

#: Echoes each line, writes a pid file, and obeys a few commands. Exits on EOF,
#: like every real engine.
ENGINE = textwrap.dedent(
    """
    import os, sys, time
    pid_dir = sys.argv[1]
    open(os.path.join(pid_dir, str(os.getpid())), "w").close()
    for line in sys.stdin:
        line = line.strip()
        if line == "crash":
            sys.stderr.write("engine: deliberate crash\\n"); sys.stderr.flush()
            sys.exit(3)
        if line == "hang":
            time.sleep(3600)
        # Binary, so Windows text mode cannot turn the newline into CRLF.
        sys.stdout.buffer.write(b'{"echo":"%s"}\\n' % line.encode())
        sys.stdout.flush()
    """
)


@pytest.fixture
def pid_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "pids"
    directory.mkdir()
    return directory


@pytest.fixture
def make_gateway(tmp_path: Path, pid_dir: Path) -> Iterator[object]:
    script = tmp_path / "engine.py"
    script.write_text(ENGINE, encoding="utf-8")
    servers: list[GatewayServer] = []

    def start(**overrides: object) -> GatewayServer:
        config = GatewayConfig(
            argv=(sys.executable, str(script), str(pid_dir)),
            **{"grace_seconds": 2.0, **overrides},  # type: ignore[arg-type]
        )
        server = GatewayServer(("127.0.0.1", 0), config)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _connect(server: GatewayServer) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=10)
    return sock


def _lines(sock: socket.socket) -> list[bytes]:
    """Everything until the gateway hangs up."""
    return list(sock.makefile("rb"))


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import subprocess

        out = subprocess.run(  # noqa: S603
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until(predicate: object, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():  # type: ignore[operator]
            return True
        time.sleep(0.05)
    return False


class TestFraming:
    def test_control_prefixes_cannot_start_a_json_line(self) -> None:
        # Every protocol line is a JSON object, which starts with "{". The
        # whole multiplexing scheme rests on that.
        for prefix in (STDERR_PREFIX, EXIT_PREFIX, KILL_LINE[:1], HEALTH_PROBE[:1]):
            assert prefix[0] < 0x20

    def test_exit_line_round_trips(self) -> None:
        assert parse_exit(exit_line(3)) == 3
        assert parse_exit(exit_line(-9)) == -9

    def test_a_garbled_exit_line_reads_as_unknown(self) -> None:
        assert parse_exit(EXIT_PREFIX + b"nonsense\n") == -1

    def test_the_client_copy_of_the_constants_matches(self) -> None:
        """Core cannot import the gateway, so it keeps its own copy.

        A drift here would turn the engine's stderr into malformed responses,
        which is exactly the failure that is hardest to diagnose.
        """
        # Run under the root environment, where core is installed.
        from voxforge_core.engines import remote

        assert remote.STDERR_PREFIX == STDERR_PREFIX
        assert remote.EXIT_PREFIX == EXIT_PREFIX
        assert remote.KILL_LINE == KILL_LINE


class TestSessions:
    def test_lines_are_forwarded_both_ways(self, make_gateway) -> None:
        server = make_gateway()
        with _connect(server) as sock:
            sock.sendall(b"hello\n")
            reply = sock.makefile("rb").readline()
        assert reply == b'{"echo":"hello"}\n'

    def test_closing_stdin_ends_the_engine_and_reports_its_exit(
        self, make_gateway
    ) -> None:
        server = make_gateway()
        with _connect(server) as sock:
            sock.sendall(b"one\n")
            sock.shutdown(socket.SHUT_WR)
            lines = _lines(sock)
        assert lines[0] == b'{"echo":"one"}\n'
        assert lines[-1] == exit_line(0)

    def test_a_crash_reports_stderr_before_the_exit_code(self, make_gateway) -> None:
        """The exit line is last, so the client already holds the explanation."""
        server = make_gateway()
        with _connect(server) as sock:
            sock.sendall(b"crash\n")
            lines = _lines(sock)
        assert lines[-1] == exit_line(3)
        stderr = [line for line in lines if line.startswith(STDERR_PREFIX)]
        assert any(b"deliberate crash" in line for line in stderr)

    def test_one_engine_per_connection(self, make_gateway, pid_dir: Path) -> None:
        server = make_gateway()
        with _connect(server) as first, _connect(server) as second:
            for sock in (first, second):
                sock.sendall(b"hi\n")
                sock.makefile("rb").readline()
            assert len(list(pid_dir.iterdir())) == 2

    def test_a_dropped_connection_kills_a_hung_engine(
        self, make_gateway, pid_dir: Path
    ) -> None:
        """Connection-death is the M0 parent-death pipe, carried over a socket.

        The engine is hung, so it will never notice its stdin closing; only the
        grace-period kill can end it.
        """
        server = make_gateway(grace_seconds=0.5)
        sock = _connect(server)
        sock.sendall(b"hang\n")
        assert _wait_until(lambda: any(pid_dir.iterdir()))
        pid = int(next(pid_dir.iterdir()).name)
        sock.close()
        assert _wait_until(lambda: not _alive(pid))

    def test_the_kill_line_ends_the_engine_without_waiting(
        self, make_gateway, pid_dir: Path
    ) -> None:
        server = make_gateway(grace_seconds=60.0)
        with _connect(server) as sock:
            sock.sendall(b"hang\n")
            assert _wait_until(lambda: any(pid_dir.iterdir()))
            pid = int(next(pid_dir.iterdir()).name)
            started = time.monotonic()
            sock.sendall(KILL_LINE)
            lines = _lines(sock)
        assert time.monotonic() - started < 10
        assert lines[-1].startswith(EXIT_PREFIX)
        assert _wait_until(lambda: not _alive(pid))

    def test_sessions_beyond_the_limit_are_refused_not_queued(
        self, make_gateway, pid_dir: Path
    ) -> None:
        server = make_gateway(max_sessions=1)
        with _connect(server) as first:
            first.sendall(b"hi\n")
            first.makefile("rb").readline()
            with _connect(server) as second:
                second.sendall(b"hi\n")
                lines = _lines(second)
        assert lines[-1] == exit_line(BUSY_EXIT_CODE)
        assert any(b"in use" in line for line in lines)
        assert len(list(pid_dir.iterdir())) == 1

    def test_a_slot_is_free_as_soon_as_the_exit_is_announced(
        self, make_gateway
    ) -> None:
        """A supervisor restarts its engine the moment it sees a crash."""
        server = make_gateway(max_sessions=1)
        for _ in range(5):
            with _connect(server) as sock:
                sock.sendall(b"crash\n")
                assert _lines(sock)[-1] == exit_line(3)
        with _connect(server) as sock:
            sock.sendall(b"again\n")
            assert sock.makefile("rb").readline() == b'{"echo":"again"}\n'

    def test_the_limit_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_sessions"):
            GatewayServer(("127.0.0.1", 0), GatewayConfig(argv=("x",), max_sessions=0))


class TestHealth:
    def test_the_probe_is_answered_without_spawning_an_engine(
        self, make_gateway, pid_dir: Path
    ) -> None:
        server = make_gateway()
        with _connect(server) as sock:
            sock.sendall(HEALTH_PROBE)
            assert sock.makefile("rb").readline() == HEALTH_REPLY
        assert list(pid_dir.iterdir()) == []

    def test_check_reports_a_running_gateway(self, make_gateway) -> None:
        assert check(make_gateway().port) is True

    def test_check_reports_nothing_listening(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free_port = probe.getsockname()[1]
        assert check(free_port, timeout=1.0) is False
