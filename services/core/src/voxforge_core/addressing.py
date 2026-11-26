"""Content addressing for generated audio.

Spec gap G1 -- incremental re-dub -- turns on being able to ask "has this exact
thing already been rendered?". The answer has to be stable across runs and
machines, and it has to change whenever anything that affects the output
changes. This is the function that decides both.

It lands in M2 rather than M7 because takes are being written now, and a hash
introduced later would leave every existing row unaddressable.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

__all__ = ["content_address"]


def content_address(
    *,
    text: str,
    engine_id: str,
    engine_voice_id: str,
    settings: dict[str, Any] | None = None,
    scheme_version: int = 1,
) -> str:
    """A stable hash over everything that determines the audio.

    Anything omitted here is something a change to which will *not* trigger a
    re-render, so the set is deliberately conservative: engine, voice, text, and
    the delivery settings.

    ``scheme_version`` is part of the input. If the hashing rules ever change,
    bumping it invalidates every existing address at once -- which is correct,
    because addresses computed under different rules are not comparable, and
    the alternative is silently reusing audio that no longer matches its key.

    Settings are serialised with sorted keys, so two dictionaries that differ
    only in insertion order produce the same address.
    """
    payload = json.dumps(
        {
            "v": scheme_version,
            "engine": engine_id,
            "voice": engine_voice_id,
            # Normalised, because trailing whitespace does not change speech and
            # should not force a re-render.
            "text": text.strip(),
            "settings": settings or {},
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
