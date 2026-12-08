"""The OpenAI-compatible audio surface (ADR-027): errors, mapping, formats.

The routes are in ``voxforge_api.routers.openai_audio``; this package is what
they translate with, kept apart so the MCP tools (ADR-028) can share it.
"""

from voxforge_api.openai_compat.errors import (
    OpenAIError,
    handle_openai_error,
    handle_validation_error,
)

__all__ = ["OpenAIError", "handle_openai_error", "handle_validation_error"]
