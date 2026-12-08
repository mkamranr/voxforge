"""pid_exists, on whichever platform the suite runs on.

The Windows branch matters most: the POSIX idiom there, os.kill(pid, 0),
sends Ctrl+C to a console group, and in CI it interrupted pytest itself.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from voxforge_core.processes import pid_exists, worker_alive


def test_this_process_exists() -> None:
    assert pid_exists(os.getpid())


def test_a_child_exists_until_it_has_exited() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert pid_exists(child.pid)
    finally:
        child.kill()
        child.wait()
    assert not pid_exists(child.pid)


def test_impossible_pids_do_not_exist() -> None:
    assert not pid_exists(0)
    assert not pid_exists(-1)


def _fake_proc(root: Path, pid: int, tgid: int, cmdline: bytes) -> Path:
    entry = root / str(pid)
    entry.mkdir(parents=True)
    (entry / "status").write_text(f"Name:\tpython\nTgid:\t{tgid}\n", encoding="utf-8")
    (entry / "cmdline").write_bytes(cmdline)
    return root


def test_a_worker_process_is_a_worker(tmp_path: Path) -> None:
    pid = os.getpid()
    cmdline = b"/venv/bin/python\x00/venv/bin/voxforge-worker\x00"
    assert worker_alive(pid, _fake_proc(tmp_path, pid, pid, cmdline))


def test_a_reused_pid_running_something_else_is_not_a_worker(tmp_path: Path) -> None:
    pid = os.getpid()
    cmdline = b"python\x00-m\x00uvicorn\x00"
    assert not worker_alive(pid, _fake_proc(tmp_path, pid, pid, cmdline))


def test_a_thread_id_is_not_a_worker(tmp_path: Path) -> None:
    """The container case: the old worker's pid is now a thread of the backend."""
    pid = os.getpid()
    cmdline = b"/venv/bin/voxforge-worker\x00"
    assert not worker_alive(pid, _fake_proc(tmp_path, pid, pid + 1, cmdline))


def test_without_proc_the_pid_check_decides(tmp_path: Path) -> None:
    assert worker_alive(os.getpid(), tmp_path / "no-proc")
    assert not worker_alive(0, tmp_path / "no-proc")
