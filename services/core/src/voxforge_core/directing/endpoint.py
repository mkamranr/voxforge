"""The endpoint compiler: a note turned into settings by an LLM (ADR-024).

Used only when ADR-014's endpoint is enabled and acknowledged. It asks for a
small JSON object, validates it, and lets :class:`Direction` clamp every
number. **Any failure falls back to the rules**: an exception, malformed
JSON, or a reply with nothing usable in it. A dub never fails because a
model answered badly.

Results are cached on disk by note and target language, so the same note is
sent once, and re-dubbing a line never changes how it is delivered.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from voxforge_core.directing.compiled import Direction
from voxforge_core.directing.rules import compile_rules

__all__ = ["compile_with_endpoint"]

_PROMPT = (
    "You direct voice actors for a dub into {target}. Turn the director's "
    "note into settings for a text-to-speech engine. Reply with one JSON "
    "object and nothing else, with these keys, each optional:\n"
    '  "tone": a few words for the register, e.g. "urgent" or "warm, quiet";\n'
    '  "length_scale": number, 1.0 is normal pace, above 1 is slower '
    "(0.7 to 1.5);\n"
    '  "noise_scale": number, expressiveness, 0.667 is normal (0.3 to 1.0);\n'
    '  "rate": 1.0 if the line must not be sped up to fit its shot, else omit;\n'
    '  "instruct": the note rewritten as one instruction to a voice actor.'
)

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _cache_file(cache_dir: Path, note: str, target: str) -> Path:
    key = hashlib.sha256(f"{target}\n{note.strip()}".encode()).hexdigest()
    return cache_dir / f"{key[:32]}.json"


def _number(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value.strip()[:200] or None if isinstance(value, str) else None


def _parse(reply: str, note: str) -> Direction | None:
    try:
        data = json.loads(_FENCE.sub("", reply.strip()))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    direction = Direction(
        rate=_number(data, "rate"),
        length_scale=_number(data, "length_scale"),
        noise_scale=_number(data, "noise_scale"),
        tone=_text(data, "tone"),
        instruct=_text(data, "instruct") or note.strip() or None,
        applied=[note.strip()],
        compiler="endpoint",
    )
    usable = (
        direction.rate,
        direction.length_scale,
        direction.noise_scale,
        direction.tone,
    )
    return direction if any(v is not None for v in usable) else None


def compile_with_endpoint(
    note: str,
    target_language: str,
    *,
    chat: Callable[[list[dict[str, str]]], str],
    cache_dir: Path | None,
) -> Direction:
    """Compile ``note`` through ``chat``, falling back to the rules."""
    cached = _cache_file(cache_dir, note, target_language) if cache_dir else None
    if cached is not None and cached.is_file():
        return Direction.from_mapping(json.loads(cached.read_text(encoding="utf-8")))

    try:
        reply = chat(
            [
                {"role": "system", "content": _PROMPT.format(target=target_language)},
                {"role": "user", "content": note},
            ]
        )
    except Exception:
        return compile_rules(note)

    direction = _parse(reply, note)
    if direction is None:
        return compile_rules(note)
    if cached is not None:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(direction.to_json(), encoding="utf-8")
    return direction
