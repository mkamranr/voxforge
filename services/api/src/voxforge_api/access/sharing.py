"""The share PIN (spec section 7, ADR-029).

Six digits, made when sharing is turned on, held in this object and nowhere
else: not on disk, not in a log. Turning sharing off or restarting the
process discards it. Failed attempts are limited per peer, and the attempted
value is never recorded.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Final

__all__ = ["PinCheck", "Sharing"]

logger = logging.getLogger("voxforge.access")

#: Failures from one peer within the window that start a lockout.
MAX_FAILURES: Final[int] = 5
WINDOW_S: Final[float] = 60.0
LOCKOUT_S: Final[float] = 60.0


class PinCheck:
    """The outcome of presenting a PIN."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    LOCKED = "locked"


class Sharing:
    """Whether sharing is on, the current PIN, and who has been guessing."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start with sharing off. ``clock`` is injectable for the lockout tests."""
        self._clock = clock
        self._lock = threading.Lock()
        self._pin: str | None = None
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        """Whether a PIN is currently set."""
        return self._pin is not None

    def enable(self) -> str:
        """Turn sharing on with a new PIN, replacing any previous one."""
        pin = f"{secrets.randbelow(1_000_000):06d}"
        with self._lock:
            self._pin = pin
            self._failures.clear()
            self._locked_until.clear()
        logger.info("sharing enabled with a new PIN")
        return pin

    def disable(self) -> None:
        """Turn sharing off; the PIN is forgotten."""
        with self._lock:
            self._pin = None
        logger.info("sharing disabled")

    def check(self, peer: str, candidate: str) -> str:
        """Compare a presented PIN, counting failures against ``peer``."""
        now = self._clock()
        with self._lock:
            if self._locked_until.get(peer, 0.0) > now:
                return PinCheck.LOCKED
            pin = self._pin
            if pin is not None and hmac.compare_digest(
                pin.encode(), candidate.strip().encode()
            ):
                self._failures.pop(peer, None)
                return PinCheck.ACCEPTED
            failures = self._failures.setdefault(peer, deque())
            failures.append(now)
            while failures and failures[0] <= now - WINDOW_S:
                failures.popleft()
            if len(failures) >= MAX_FAILURES:
                self._locked_until[peer] = now + LOCKOUT_S
                failures.clear()
                logger.warning("share PIN locked for %s after repeated failures", peer)
        logger.info("share PIN rejected from %s", peer)
        return PinCheck.REJECTED
