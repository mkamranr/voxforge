"""Exit when the process that launched us goes away.

Spec section 9 requires that closing the desktop window leaves no orphaned
Python process. Relying on the shell to kill us on the way out is not enough:
the shell may itself be killed by a signal that runs no destructors, and then
nobody sends us anything.

The mechanism is a pipe rather than a PID check. The parent spawns us holding
the write end of our stdin and never writes to it. While the parent lives the
read blocks; the instant it dies -- cleanly, on SIGTERM, or on SIGKILL -- the
kernel closes the write end and our read returns EOF. There is no polling
interval to tune, no PID-reuse race, and the behaviour is the same on Windows.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
from typing import BinaryIO

__all__ = ["ENV_FLAG", "is_enabled", "wait_for_parent_exit", "watch_parent_via_stdin"]

#: Set by the desktop shell to opt in. Absent for terminal and CI launches,
#: where stdin is a tty or /dev/null and EOF means nothing about a parent.
ENV_FLAG = "VOXFORGE_EXIT_ON_PARENT_EOF"


def is_enabled(environ: dict[str, str] | None = None) -> bool:
    """Whether the shell asked for parent-death detection.

    Exactly ``"1"``. Accepting ``"true"`` or any non-empty value would make it
    too easy to arm this accidentally in a terminal, where stdin closing is
    routine and would kill the server for no reason.
    """
    source = os.environ if environ is None else environ
    return source.get(ENV_FLAG) == "1"


def wait_for_parent_exit(stream: BinaryIO) -> None:
    """Block until ``stream`` reaches EOF or becomes unusable.

    Separated from the exit action so the waiting half can be tested without
    terminating the test runner.
    """
    try:
        while stream.read(1):
            # The parent is not expected to write. Anything it does send is
            # ignored rather than treated as a shutdown signal.
            continue
    except (OSError, ValueError):
        # Stream closed or otherwise unusable: treat as the parent going away.
        return


def _default_exit() -> None:
    # os._exit, not sys.exit: this runs on a daemon thread, where SystemExit
    # would only unwind that thread and leave the server serving.
    os._exit(0)


def watch_parent_via_stdin(
    stream: BinaryIO | None = None,
    *,
    on_parent_exit: Callable[[], None] = _default_exit,
    environ: dict[str, str] | None = None,
) -> threading.Thread | None:
    """Start the watchdog if the shell asked for it.

    Returns the thread, or ``None`` when the environment flag is unset.
    """
    if not is_enabled(environ):
        return None

    target = stream if stream is not None else sys.stdin.buffer

    def run() -> None:
        wait_for_parent_exit(target)
        on_parent_exit()

    thread = threading.Thread(target=run, name="voxforge-parent-watch", daemon=True)
    thread.start()
    return thread
