"""Control lines the gateway adds to the engine protocol.

The engine protocol (``voxforge_core.engines.protocol``) is newline-delimited
JSON, so every protocol line starts with ``{``. A line that starts with an
ASCII control character can never be confused with one, which lets the gateway
carry three extra things over the same socket without touching the engines:

- the engine's stderr, so a crash still reports the engine's last words;
- its exit code, so "exited with code 3" survives the network hop;
- a kill request, so a watchdog can stop a wedged engine without waiting out a
  grace period.

``voxforge_core.engines.remote`` holds the other end of this. The two copies of
these constants are compared by a test, because the gateway must stay
stdlib-only and cannot import from core.
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "EXIT_PREFIX",
    "HEALTH_PROBE",
    "HEALTH_REPLY",
    "KILL_LINE",
    "STDERR_PREFIX",
    "exit_line",
    "parse_exit",
]

#: Gateway → client: one line of the engine's stderr follows the prefix.
STDERR_PREFIX: Final[bytes] = b"\x1e"

#: Gateway → client: the engine exited; its return code follows the prefix.
EXIT_PREFIX: Final[bytes] = b"\x1f"

#: Client → gateway: kill the engine now, without a grace period.
KILL_LINE: Final[bytes] = b"\x18\n"

#: Client → gateway, as the first line only: answer without spawning an engine.
#: Used by the container health check, which must not load a model every time
#: it runs.
HEALTH_PROBE: Final[bytes] = b"\x05health\n"
HEALTH_REPLY: Final[bytes] = b"\x05ok\n"


def exit_line(returncode: int) -> bytes:
    """The line announcing the engine's exit."""
    return EXIT_PREFIX + str(returncode).encode("ascii") + b"\n"


def parse_exit(line: bytes) -> int:
    """The return code from an exit line. Unknown or garbled reads as -1."""
    try:
        return int(line[len(EXIT_PREFIX) :].strip())
    except ValueError:
        return -1
