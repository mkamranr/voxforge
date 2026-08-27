"""Human and JSON output.

Spec section 3 asks for a JSON output mode. Two rules make it worth having:

- JSON goes to stdout and nothing else does, so a caller can pipe stdout into
  a parser without filtering. Progress and diagnostics go to stderr.
- The JSON shape is the same whether the command succeeded or failed, so a
  script does not have to guess which shape it received before reading it.
"""

from __future__ import annotations

import json
import sys
from typing import Any

__all__ = ["Reporter"]


class Reporter:
    """Writes results, in whichever mode was asked for."""

    def __init__(self, *, as_json: bool, quiet: bool = False) -> None:
        """Configure output mode."""
        self.as_json = as_json
        self.quiet = quiet

    def note(self, message: str) -> None:
        """Progress, to stderr. Never appears in piped stdout."""
        if not self.quiet and not self.as_json:
            print(message, file=sys.stderr)

    def warn(self, message: str) -> None:
        """A warning, to stderr, shown even in JSON mode."""
        print(f"warning: {message}", file=sys.stderr)

    def success(self, human: str, data: dict[str, Any] | None = None) -> None:
        """Report success."""
        if self.as_json:
            print(json.dumps({"ok": True, **(data or {})}, indent=2, default=str))
        elif not self.quiet:
            print(human)

    def failure(self, message: str, *, code: str = "error") -> None:
        """Report failure.

        Human output goes to stderr so that a failed run pipes nothing into a
        consumer expecting results. JSON goes to stdout, because a caller in
        JSON mode is parsing stdout and a machine-readable failure is more
        useful there than an empty stream.
        """
        if self.as_json:
            print(
                json.dumps(
                    {"ok": False, "error": {"code": code, "message": message}}, indent=2
                )
            )
        else:
            print(f"error: {message}", file=sys.stderr)

    def table(self, rows: list[dict[str, Any]], columns: list[str]) -> None:
        """Print rows, as JSON or as an aligned table."""
        if self.as_json:
            print(json.dumps(rows, indent=2, default=str))
            return
        if not rows:
            print("(none)")
            return

        widths = {
            column: max(len(column), *(len(str(row.get(column, ""))) for row in rows))
            for column in columns
        }
        print("  ".join(column.ljust(widths[column]) for column in columns))
        print("  ".join("-" * widths[column] for column in columns))
        for row in rows:
            print(
                "  ".join(
                    str(row.get(column, "")).ljust(widths[column]) for column in columns
                )
            )
