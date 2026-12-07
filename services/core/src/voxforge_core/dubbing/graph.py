"""What each line of a dub depends on (ADR-023).

Every artefact a line produces has an address: a hash of exactly the inputs
that determine it. The addresses are stored on the segment row, so a re-dub
can ask "what does this edit invalidate?" by recomputing addresses and
comparing, rather than by re-running everything and hoping a cache catches
it.

```
translation  = H(source text, languages, tone, translator, chain on/off)
speech       = H(spoken text, voice, engine, model hash, synthesis settings)
fit          = H(speech, shot window, headroom, speed ceiling)
placement    = layout(every fitted line)          see dubbing.timeline
```

Each level is recomputed from the level above *after* it is rebuilt, so an
unchanged output stops the cascade: a re-translation that gives the same
sentence produces the same speech address and synthesizes nothing.

Anything left out of an address is something that will not trigger a
rebuild when it changes. That makes the input lists conservative, and the
scheme version is part of every address so a rule change invalidates all of
them at once instead of comparing hashes made under different rules.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

__all__ = [
    "SCHEME_VERSION",
    "fit_address",
    "speech_address",
    "stale",
    "translation_address",
]

SCHEME_VERSION = 1


def _address(kind: str, inputs: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {"v": SCHEME_VERSION, "kind": kind, **inputs},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def translation_address(
    *,
    source_text: str,
    source_language: str | None,
    target_language: str,
    tone: str | None,
    translator: str,
    chain: bool,
) -> str:
    """What one line's translation depends on.

    ``chain`` is whether ADR-019's reflect/adapt pass ran. Its output is not a
    pure function of these inputs, but configuring or removing the endpoint
    changes what a line *should* be, so it is an input here.
    """
    return _address(
        "translation",
        {
            "text": source_text.strip(),
            "source": source_language,
            "target": target_language,
            "tone": tone or None,
            "translator": translator,
            "chain": chain,
        },
    )


def speech_address(
    *,
    text: str,
    engine_id: str,
    engine_voice_id: str,
    model_sha256: str,
    settings: Mapping[str, Any],
) -> str:
    """What one line's rendered speech depends on.

    The settings are the voice profile's merged with the line's compiled
    direction (ADR-024), so a direction that changes delivery changes this.
    """
    return _address(
        "speech",
        {
            "text": text.strip(),
            "engine": engine_id,
            "voice": engine_voice_id,
            "model": model_sha256,
            "settings": dict(settings),
        },
    )


def fit_address(
    *, speech: str, window_s: float, headroom_s: float, max_speed: float
) -> str:
    """What one fitted line depends on: its speech and the room it has.

    Durations are rounded to the millisecond, so float noise in a stored
    timing cannot make an unchanged line look changed.
    """
    return _address(
        "fit",
        {
            "speech": speech,
            "window_ms": round(window_s * 1000),
            "headroom_ms": round(headroom_s * 1000),
            "max_speed": round(max_speed, 4),
        },
    )


def stale(
    stored: Mapping[int, str | None], current: Mapping[int, str | None]
) -> set[int]:
    """The lines whose current address differs from the stored one.

    A line with no stored address is stale: it was never built, or was built
    before addresses were stored. A line whose current address is None needs
    nothing (it has no text to speak), unless something was stored for it.
    """
    return {index for index, address in current.items() if address != stored.get(index)}
