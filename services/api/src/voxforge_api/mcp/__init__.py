"""MCP: the tools, the server and ``/mcp`` (ADR-028)."""

from voxforge_api.mcp.http import MCP_PATH, install
from voxforge_api.mcp.server import build_server

__all__ = ["MCP_PATH", "build_server", "install"]
