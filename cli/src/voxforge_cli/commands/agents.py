"""``voxforge agents`` and ``voxforge mcp`` (ADR-028).

``agents`` reads and sets the voice each MCP client speaks in, in the same
table Settings and the API use. ``mcp`` is the stdio transport for agents
that launch their tools as subprocesses: a proxy to the running backend's
``/mcp``, not a second backend, so there is still one worker per data
directory (ADR-015).
"""

from __future__ import annotations

import argparse
import os
from typing import Any

from voxforge_cli.commands._context import Context
from voxforge_cli.exit_codes import ExitCode
from voxforge_core import agents
from voxforge_core.db.base import create_database_engine
from voxforge_core.db.models import Base

__all__ = ["add_parsers", "cmd_agents", "cmd_mcp"]


def add_parsers(commands: Any) -> None:
    """Register ``agents`` and ``mcp`` on the top-level parser."""
    agents_parser = commands.add_parser(
        "agents", help="the voice each MCP agent speaks in"
    )
    actions = agents_parser.add_subparsers(dest="agents_action", required=True)
    actions.add_parser("list", help="agents seen or bound, and their voices")
    bind = actions.add_parser("bind", help="bind a voice to an agent")
    bind.add_argument("name", help="the client name the agent sends")
    bind.add_argument("voice", help="a voice name or id")
    unbind = actions.add_parser("unbind", help="remove an agent's voice")
    unbind.add_argument("name")

    mcp = commands.add_parser(
        "mcp", help="MCP over stdio, proxied to the running backend"
    )
    mcp.add_argument(
        "--url",
        help="the backend's MCP endpoint (default http://127.0.0.1:<port>/mcp)",
    )


def cmd_agents(context: Context, args: argparse.Namespace) -> int:
    """List, bind or unbind."""
    reporter = context.reporter
    db = create_database_engine(context.settings.database_path)
    Base.metadata.create_all(db)
    try:
        if args.agents_action == "list":
            rows = [
                {
                    "name": agent.client_name,
                    "voice": agent.profile_name or "-",
                    "last_seen": agent.last_seen_at.isoformat(timespec="seconds")
                    if agent.last_seen_at
                    else "never",
                }
                for agent in agents.list_agents(db)
            ]
            reporter.table(rows, ["name", "voice", "last_seen"])
            return int(ExitCode.OK)
        if args.agents_action == "bind":
            bound = agents.bind(db, args.name, args.voice)
            reporter.success(
                f"{bound.client_name} now speaks as {bound.profile_name}",
                {"name": bound.client_name, "profile_id": bound.profile_id},
            )
            return int(ExitCode.OK)
        if not agents.unbind(db, args.name):
            reporter.failure(f"{args.name} has no voice bound", code="not_found")
            return int(ExitCode.NOT_FOUND)
        reporter.success(f"{args.name} has no voice now", {"name": args.name})
        return int(ExitCode.OK)
    except LookupError as error:
        reporter.failure(str(error), code="not_found")
        return int(ExitCode.NOT_FOUND)
    except ValueError as error:
        reporter.failure(str(error), code="usage")
        return int(ExitCode.USAGE)
    finally:
        db.dispose()


def cmd_mcp(context: Context, args: argparse.Namespace) -> int:
    """Proxy stdio to the backend until the agent closes stdin."""
    import anyio
    import httpx2

    from voxforge_cli.mcp_proxy import proxy

    settings = context.settings
    url = args.url or f"http://127.0.0.1:{settings.port}/mcp"
    headers: dict[str, str] = {}
    key = os.environ.get("VOXFORGE_API_KEY")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    health = url.rsplit("/mcp", 1)[0] + "/healthz"
    try:
        httpx2.get(health, headers=headers, timeout=5).raise_for_status()
    except httpx2.HTTPError as error:
        context.reporter.failure(
            f"no VoxForge backend answered at {health} ({error}). Start it with "
            "`voxforge serve`, the desktop app, or `docker compose up -d`."
        )
        return int(ExitCode.FAILURE)
    anyio.run(proxy, url, headers)
    return int(ExitCode.OK)
