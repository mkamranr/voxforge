"""pid_exists, on whichever platform the suite runs on.

The Windows branch matters most: the POSIX idiom there, os.kill(pid, 0),
sends Ctrl+C to a console group, and in CI it interrupted pytest itself.
"""

from __future__ import annotations

import os
import subprocess
import sys

from voxforge_core.processes import pid_exists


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
