"""Console entry point: ``python -m voxforge_engine_gateway``.

Serve::

    python -m voxforge_engine_gateway --module voxforge_engine_piper

Health check (used by the container's HEALTHCHECK; spawns no engine)::

    python -m voxforge_engine_gateway --check
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from voxforge_engine_gateway.framing import HEALTH_PROBE, HEALTH_REPLY
from voxforge_engine_gateway.server import GatewayConfig, GatewayServer

#: Fixed inside every engine container. Engines publish no ports (ADR-018), so
#: there is nothing on the host for this to collide with.
DEFAULT_PORT = 7700


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="voxforge-engine-gateway")
    parser.add_argument(
        "--module",
        # From the environment by default, so an engine image can name its
        # module without a shell to expand it.
        default=os.environ.get("VOXFORGE_ENGINE_MODULE") or None,
        help="engine module to run per connection, e.g. voxforge_engine_piper",
    )
    parser.add_argument(
        "--python",
        default=os.environ.get("VOXFORGE_ENGINE_PYTHON", sys.executable),
        help="interpreter for the engine; defaults to this one",
    )
    # Every interface inside the container, deliberately: the container's own
    # network is the boundary. Compose puts engines on an internal network and
    # publishes no port, which a test over compose.yaml enforces.
    parser.add_argument("--host", default="0.0.0.0")  # noqa: S104
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("VOXFORGE_GATEWAY_PORT", DEFAULT_PORT)),
    )
    parser.add_argument("--max-sessions", type=int, default=2)
    parser.add_argument("--grace", type=float, default=5.0)
    parser.add_argument("--cwd", type=Path, default=None)
    parser.add_argument(
        "--check",
        action="store_true",
        help="probe a running gateway and exit 0 if healthy",
    )
    return parser.parse_args(argv)


def check(port: int, *, host: str = "127.0.0.1", timeout: float = 3.0) -> bool:
    """Whether a gateway on ``host:port`` answers the health probe."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.sendall(HEALTH_PROBE)
            return sock.makefile("rb").readline() == HEALTH_REPLY
    except OSError:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    """Serve until interrupted, or run the health check."""
    args = _parse(argv)
    if args.check:
        return 0 if check(args.port) else 1
    if not args.module:
        print("error: --module is required", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    config = GatewayConfig(
        argv=(args.python, "-m", args.module),
        cwd=args.cwd,
        max_sessions=args.max_sessions,
        grace_seconds=args.grace,
    )
    with GatewayServer((args.host, args.port), config) as server:
        logging.getLogger("voxforge.gateway").info(
            "serving %s on %s:%d", args.module, args.host, server.port
        )
        with suppress(KeyboardInterrupt):
            server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
