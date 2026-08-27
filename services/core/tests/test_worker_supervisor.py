"""The worker's lifetime, with real processes.

ADR-015 makes the process tree three deep, and every level is a place to leave
something running. These tests use the actual worker binary rather than a stub,
because the property under test -- "killing the parent leaves nothing behind"
-- is a property of the operating system, not of any code that could be mocked.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from voxforge_core.jobs.supervisor import WorkerProcess, WorkerStartError

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKER = REPO_ROOT / ".venv" / "bin" / "voxforge-worker"

pytestmark = pytest.mark.skipif(
    not WORKER.is_file(), reason="worker not installed; run scripts/bootstrap.sh"
)


def alive(pid: int) -> bool:
    """Whether a process exists, from the outside.

    Signal 0 checks without delivering anything -- but it also succeeds for a
    *zombie*: a process that has exited and whose parent has not reaped it.
    That is only meaningful for a child of some other process. Where the handle
    is available, ``Popen.wait`` is the right question, because it reaps.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - exists but is not ours
        return True
    return True


def wait_until_gone(pid: int, *, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def isolated_env(tmp_path: Path) -> dict[str, str]:
    """Keep the worker away from the developer's real ~/.voxforge.

    M0 shipped a bug that wrote to it during a test run. Every test that starts
    a real process points it somewhere disposable.
    """
    return {"VOXFORGE_DATA_DIR": str(tmp_path / "data")}


@pytest.fixture
def spawn(isolated_env: dict[str, str]) -> Iterator[Callable[[], WorkerProcess]]:
    """Start workers that are stopped however the test ends.

    Not decoration. An earlier version of this file constructed WorkerProcess
    inline, so a failing assertion skipped ``stop()`` -- and two workers from a
    red test run were still on this machine ninety minutes later, adopted by
    init. A test suite that can litter the developer's process table is a test
    suite nobody will run twice.
    """
    started: list[WorkerProcess] = []

    def make() -> WorkerProcess:
        worker = WorkerProcess(WORKER, env=isolated_env)
        started.append(worker)
        worker.start()
        return worker

    yield make

    for worker in started:
        worker.stop()


def test_the_worker_starts_and_stops(spawn: Callable[[], WorkerProcess]) -> None:
    worker = spawn()
    pid = worker.pid
    assert pid is not None
    assert worker.running

    worker.stop()

    assert not worker.running
    assert wait_until_gone(pid)


def test_starting_twice_does_not_spawn_a_second(
    spawn: Callable[[], WorkerProcess],
) -> None:
    worker = spawn()
    first = worker.pid
    worker.start()

    assert worker.pid == first


def test_closing_the_pipe_is_enough_to_stop_it(
    spawn: Callable[[], WorkerProcess],
) -> None:
    """The polite path: no signal is sent, and the worker still exits.

    This is what lets a worker finish the item it is on before stopping, which
    is the difference between resuming one item back and a whole stage back.
    """
    worker = spawn()
    assert worker.pid is not None

    process = worker._process
    assert process is not None and process.stdin is not None
    process.stdin.close()

    # wait(), not a pid probe: this process is the worker's parent, so an
    # exited-but-unreaped worker still answers signal 0 and would look alive.
    assert process.wait(timeout=20) == 0, worker.stderr_tail
    worker.stop()


def test_a_missing_worker_says_what_to_do(tmp_path: Path) -> None:
    with pytest.raises(WorkerStartError, match=r"bootstrap\.sh"):
        WorkerProcess(tmp_path / "not-here").start()


def test_stopping_something_never_started_is_harmless() -> None:
    WorkerProcess(WORKER).stop()


def test_the_worker_does_not_survive_a_killed_parent(tmp_path: Path) -> None:
    """The property the parent-death pipe exists for.

    ``kill -9`` runs no cleanup code -- no atexit, no signal handler, no Rust
    Drop. M0 learned this when the backend survived its own shell. The only
    thing that still happens is that the parent's file descriptors close, which
    is why the pipe, and not a destructor, is the mechanism.
    """
    data_dir = tmp_path / "data"
    parent_script = tmp_path / "parent.py"
    parent_script.write_text(
        "import sys, time\n"
        f"sys.path.insert(0, {str(REPO_ROOT / 'services/core/src')!r})\n"
        "from pathlib import Path\n"
        "from voxforge_core.jobs.supervisor import WorkerProcess\n"
        f"worker = WorkerProcess(Path({str(WORKER)!r}),"
        f" env={{'VOXFORGE_DATA_DIR': {str(data_dir)!r}}})\n"
        "worker.start()\n"
        "print(worker.pid, flush=True)\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )

    parent_err = tmp_path / "parent.err"
    # Popen as a context manager, so the stdout pipe is closed however this
    # ends. Left open it is a leaked descriptor, which pytest reports as an
    # unraisable ResourceWarning from wherever the collector happens to be --
    # nowhere near this test.
    with (
        parent_err.open("w", encoding="utf-8") as errors,
        subprocess.Popen(  # noqa: S603
            [sys.executable, str(parent_script)],
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
        ) as parent,
    ):
        try:
            assert parent.stdout is not None
            line = parent.stdout.readline().strip()
            assert line, f"parent produced no pid; stderr:\n{parent_err.read_text()}"
            worker_pid = int(line)
            assert alive(worker_pid)

            # No chance to clean up after itself.
            os.kill(parent.pid, signal.SIGKILL)
            parent.wait(timeout=10)

            # Nothing here reaps the worker -- its parent is gone, so init
            # adopts and reaps it. A pid probe is the honest question.
            assert wait_until_gone(worker_pid), (
                "the worker outlived a SIGKILLed parent; the parent-death "
                f"pipe is not doing its job. Parent stderr:\n"
                f"{parent_err.read_text()}"
            )
        finally:
            if parent.poll() is None:  # pragma: no cover - early failure only
                parent.kill()
