"""Direction notes, compiled into settings the pipeline can use (ADR-024).

A note such as "a bit slower, and calm" is compiled once, when it is saved,
into a :class:`Direction`. Only that structure reaches translation,
synthesis and fitting, so the same note always produces the same audio and
the line's addresses stay content addresses.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from voxforge_core.directing.compiled import Direction
from voxforge_core.directing.endpoint import compile_with_endpoint
from voxforge_core.directing.rules import compile_rules

__all__ = [
    "Chat",
    "Direction",
    "compile_note",
    "compile_rules",
    "compile_with_endpoint",
]

#: One completion from the ADR-014 endpoint.
Chat = Callable[[list[dict[str, str]]], str]


def compile_note(
    note: str, target_language: str, *, chat: Chat | None, cache_dir: Path | None
) -> Direction:
    """Compile ``note`` with the endpoint when there is one, else the rules."""
    if chat is not None:
        return compile_with_endpoint(
            note, target_language, chat=chat, cache_dir=cache_dir
        )
    return compile_rules(note)
