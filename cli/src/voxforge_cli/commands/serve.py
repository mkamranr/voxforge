"""``voxforge serve``: the backend with no desktop (spec section 3, ADR-029).

Runs ``voxforge-api`` from the same environment in the foreground; the
backend starts and supervises its worker as it does under the desktop shell.
``--expose`` binds every interface and turns the gates on, and is refused
without ``VOXFORGE_API_KEY``, before anything starts.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core.config import Settings

__all__ = ["add_parsers", "api_executable", "cmd_serve"]


def add_parsers(commands: Any) -> None:
    """Register ``serve`` on the top-level parser."""
    serve = commands.add_parser(
        "serve", help="run the backend and its worker with no desktop"
    )
    serve.add_argument(
        "--expose",
        action="store_true",
        help=(
            "listen on every interface; every request then needs "
            "VOXFORGE_API_KEY or the share PIN (ADR-029)"
        ),
    )
    serve.add_argument("--port", type=int, help="port to listen on (default 8756)")


def api_executable() -> Path:
    """``voxforge-api`` beside this interpreter, as the workspace installs it."""
    name = "voxforge-api.exe" if sys.platform == "win32" else "voxforge-api"
    return Path(sys.executable).parent / name


def cmd_serve(context: Context, args: argparse.Namespace) -> int:
    """Start the backend in the foreground and return its exit status."""
    reporter = context.reporter
    environment = dict(os.environ)
    if args.expose:
        environment["VOXFORGE_EXPOSE"] = "1"
    if args.port is not None:
        environment["VOXFORGE_PORT"] = str(args.port)

    overrides: dict[str, Any] = {"expose": args.expose or context.settings.expose}
    if args.port is not None:
        overrides["port"] = args.port
    try:
        settings = Settings(**overrides)
    except ValidationError as error:
        reporter.failure(
            "; ".join(str(problem["msg"]) for problem in error.errors()), code="usage"
        )
        return int(ExitCode.USAGE)

    executable = api_executable()
    if not executable.is_file():
        reporter.failure(
            f"voxforge-api is not installed beside this voxforge ({executable}); "
            "run `bash scripts/bootstrap.sh`, or use the compose stack"
        )
        return int(ExitCode.FAILURE)

    mode = (
        "exposed: every request needs the API key or the share PIN"
        if settings.expose
        else "loopback only"
    )
    reporter.note(f"serving on {settings.bind_host}:{settings.port} ({mode})")
    return subprocess.run([str(executable)], env=environment, check=False).returncode  # noqa: S603
