"""Whether a process exists, asked from outside it.

``os.kill(pid, 0)`` is the POSIX idiom, and on Windows it is something else
entirely: signal 0 is ``CTRL_C_EVENT``, so the call sends Ctrl+C to a console
process group -- which can be the caller's own. Windows is asked through its
process API instead.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = ["pid_exists", "worker_alive"]


def pid_exists(pid: int) -> bool:
    """Whether ``pid`` names a running process.

    Advisory, because pids are reused (ADR-016). On POSIX a zombie counts as
    existing; where a ``Popen`` handle is available, ``wait`` is the better
    question because it reaps.
    """
    if pid <= 0:
        return False
    # Bound to a local first: mypy narrows `sys.platform` to the platform it
    # checks on, which makes the other branch look unreachable.
    system: str = sys.platform
    if system == "win32":
        return _windows_pid_exists(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by someone else
        return True
    return True


def _windows_pid_exists(pid: int) -> bool:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    access_denied = 5

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        # Denied means it exists and belongs to someone else.
        error: int = ctypes.get_last_error()  # type: ignore[attr-defined,unused-ignore]
        return error == access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def worker_alive(pid: int, proc: Path = Path("/proc")) -> bool:
    """Whether ``pid`` is a running VoxForge job worker.

    A bare pid check is not enough where pids restart: a container brought
    back up numbers from 1 again, and on Linux a *thread* id answers signal 0
    too, so the old worker's pid named one of the new backend's threads and
    its job was never requeued. Where ``/proc`` exists the pid must be a
    process (its thread group leader) running ``voxforge-worker``; elsewhere
    this is ``pid_exists``.
    """
    if not pid_exists(pid):
        return False
    entry = proc / str(pid)
    if not proc.is_dir():
        return True
    try:
        status = (entry / "status").read_text(encoding="utf-8", errors="replace")
        cmdline = (entry / "cmdline").read_bytes()
    except OSError:
        # Gone between the two checks, or not ours to read.
        return entry.exists()
    leader = next(
        (line.split()[1] for line in status.splitlines() if line.startswith("Tgid:")),
        None,
    )
    if leader != str(pid):
        return False
    return b"voxforge-worker" in cmdline or b"voxforge_worker" in cmdline
