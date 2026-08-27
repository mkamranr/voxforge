"""Structured logs, behind the flag gap G6 asks for.

JSON when the flag is set, plain text otherwise. Both, rather than picking one:
a developer reading a terminal wants text, and a script parsing a bug report
wants JSON. Making that a flag costs one formatter.

Nothing here transmits anything. Logs go to stderr, which is where the
supervisor is already reading them from.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

__all__ = ["JsonFormatter", "configure_logging"]

#: Attributes LogRecord always carries. Anything else a caller attached with
#: ``extra=`` is theirs and is included in the output; without this set there
#: would be no way to tell the two apart.
_STANDARD = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    """One JSON object per line.

    Never raises. A formatter that throws takes down the thing it was meant to
    be reporting on, and the traceback it produces is about itself rather than
    about whatever went wrong -- which is the single most annoying way to lose
    a diagnosis.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Render one record."""
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        for key, value in record.__dict__.items():
            if key not in _STANDARD:
                payload[key] = value

        try:
            return json.dumps(payload, ensure_ascii=False, default=str)
        except (TypeError, ValueError):  # pragma: no cover - default= covers it
            return json.dumps(
                {
                    "ts": payload["ts"],
                    "level": payload["level"],
                    "logger": payload["logger"],
                    "message": payload["message"],
                    "note": "structured fields were not serialisable",
                }
            )


def configure_logging(*, json_logs: bool, level: str = "info") -> None:
    """Install the root handler. Idempotent: replaces whatever was there.

    Replacing rather than adding, because being called twice is normal -- the
    backend configures logging, and so does a worker started in-process by a
    test -- and adding would double every line.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        JsonFormatter()
        if json_logs
        else logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
