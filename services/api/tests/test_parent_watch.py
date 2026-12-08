"""The parent-death watchdog.

Regression coverage for an orphaned-process bug found during M0 verification:
the desktop shell relied on a Rust destructor to kill the backend, and a signal
that terminates the shell runs no destructor, so the backend survived.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading

import pytest

from voxforge_api.parent_watch import (
    ENV_FLAG,
    is_enabled,
    wait_for_parent_exit,
    watch_parent_via_stdin,
)
from voxforge_core.processes import pid_exists


def test_disabled_when_the_flag_is_absent() -> None:
    """A terminal or CI launch must not arm it -- stdin EOF is normal there."""
    assert is_enabled({}) is False


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "TRUE", " 1"])
def test_requires_exactly_one(value: str) -> None:
    assert is_enabled({ENV_FLAG: value}) is False


def test_enabled_for_exactly_one() -> None:
    assert is_enabled({ENV_FLAG: "1"}) is True


def test_watch_returns_none_when_disabled() -> None:
    assert watch_parent_via_stdin(environ={}) is None


def test_wait_returns_when_the_write_end_closes() -> None:
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as stream:
        os.close(write_fd)
        wait_for_parent_exit(stream)  # returns, rather than blocking forever


def test_wait_ignores_data_and_returns_only_on_eof() -> None:
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"noise the parent should not be sending")
    with os.fdopen(read_fd, "rb") as stream:
        os.close(write_fd)
        wait_for_parent_exit(stream)


def test_wait_returns_on_an_already_closed_stream() -> None:
    read_fd, write_fd = os.pipe()
    stream = os.fdopen(read_fd, "rb")
    stream.close()
    os.close(write_fd)
    wait_for_parent_exit(stream)  # ValueError swallowed, not raised


def test_the_exit_action_fires_on_eof() -> None:
    """The whole point: EOF must trigger the shutdown callback."""
    fired = threading.Event()
    read_fd, write_fd = os.pipe()

    with os.fdopen(read_fd, "rb") as stream:
        thread = watch_parent_via_stdin(
            stream,
            on_parent_exit=fired.set,
            environ={ENV_FLAG: "1"},
        )
        assert thread is not None
        assert thread.daemon, "must not keep the interpreter alive"

        os.close(write_fd)

        assert fired.wait(timeout=10), "closing the pipe did not trigger exit"


def test_the_exit_action_does_not_fire_while_the_parent_lives() -> None:
    fired = threading.Event()
    read_fd, write_fd = os.pipe()
    stream = os.fdopen(read_fd, "rb")
    try:
        watch_parent_via_stdin(
            stream,
            on_parent_exit=fired.set,
            environ={ENV_FLAG: "1"},
        )
        assert not fired.wait(timeout=1.0)
    finally:
        # Order matters. Closing a BufferedReader while another thread is
        # blocked inside its read() deadlocks: close() waits for the buffer
        # lock that the reader is holding across the syscall. Release the
        # reader by closing the write end first, then close the stream.
        os.close(write_fd)
        fired.wait(timeout=5.0)
        stream.close()


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603
            ["taskkill", "/F", "/PID", str(pid)],  # noqa: S607
            capture_output=True,
            check=False,
        )
    else:
        os.kill(pid, 9)


@pytest.mark.integration
def test_a_real_child_dies_when_its_parent_is_sigkilled() -> None:
    """End-to-end, with SIGKILL -- the case where no cleanup code runs at all.

    Shape: pytest spawns a shell stand-in, which spawns a backend stand-in
    holding the pipe. SIGKILL the middle process; the grandchild must exit on
    its own because nothing is left to tell it to.
    """
    backend_source = textwrap.dedent(
        """
        import sys, time
        from voxforge_api.parent_watch import watch_parent_via_stdin
        watch_parent_via_stdin()
        sys.stderr.write("backend-ready\\n"); sys.stderr.flush()
        time.sleep(120)
        """
    )
    shell_source = textwrap.dedent(
        f"""
        import subprocess, sys
        child = subprocess.Popen(
            [sys.executable, "-c", {backend_source!r}],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        assert child.stderr.readline().strip() == b"backend-ready"
        sys.stdout.write(str(child.pid) + "\\n"); sys.stdout.flush()
        child.wait()
        """
    )

    env = {**os.environ, ENV_FLAG: "1"}
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", shell_source],
        stdout=subprocess.PIPE,
        env=env,
    ) as shell:
        assert shell.stdout is not None
        backend_pid = int(shell.stdout.readline().strip())

        # The backend is alive, and it is a grandchild -- not our child.
        assert pid_exists(backend_pid)

        shell.kill()  # SIGKILL: no destructors, no handlers, nothing.
        shell.wait(timeout=10)

    deadline = 10.0
    step = 0.1
    waited = 0.0
    while waited < deadline:
        if not pid_exists(backend_pid):
            return  # Gone. This is the guarantee.
        threading.Event().wait(step)
        waited += step

    _kill(backend_pid)  # Do not leak it out of the test run.
    pytest.fail(
        f"backend pid {backend_pid} survived its parent being SIGKILLed; "
        "spec section 9 requires it to exit"
    )
