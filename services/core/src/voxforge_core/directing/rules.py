"""The offline compiler: a small English vocabulary (ADR-024).

Deterministic and always available. Each word moves Piper's settings by a
documented factor, an intensifier before it scales that factor, and every
word it does not know is reported rather than silently dropped.

Each group multiplies Piper's ``length_scale`` (above 1 is slower), sets its
``noise_scale`` (expressiveness), may forbid compression in stage 8, and
names a tone for the adapt pass:

- slower, slow, slowly, unhurried: length x1.15, no compression;
- faster, fast, quickly, quick, brisk: length x0.90;
- calm, calmly, gentle, gently, soft, softly: length x1.05, noise 0.50, calm;
- urgent, urgently, tense, hurried: length x0.90, noise 0.80, urgent;
- whisper, whispered, whispering, hushed: length x1.10, noise 0.40, hushed;
- loud, loudly, shout, shouted: noise 0.80, loud;
- sad, sadly, somber, sombre: length x1.10, noise 0.50, no compression, sad;
- excited, happy, cheerful, energetic: length x0.92, noise 0.80, excited.

Intensifiers: "a bit", "a little", "slightly" halve the next word's effect;
"very", "much", "really", "a lot" make it one and a half times as strong.
Piper cannot change volume, so "loud" sets only the tone and expressiveness.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voxforge_core.directing.compiled import Direction

__all__ = ["VOCABULARY", "compile_rules"]


@dataclass(frozen=True, slots=True)
class _Effect:
    length: float = 1.0
    noise: float | None = None
    no_compression: bool = False
    tone: str | None = None


_SLOWER = _Effect(length=1.15, no_compression=True)
_FASTER = _Effect(length=0.90)
_CALM = _Effect(length=1.05, noise=0.50, tone="calm")
_URGENT = _Effect(length=0.90, noise=0.80, tone="urgent")
_WHISPER = _Effect(length=1.10, noise=0.40, tone="hushed")
_LOUD = _Effect(noise=0.80, tone="loud")
_SAD = _Effect(length=1.10, noise=0.50, no_compression=True, tone="sad")
_EXCITED = _Effect(length=0.92, noise=0.80, tone="excited")

VOCABULARY: dict[str, _Effect] = {
    **dict.fromkeys(("slower", "slow", "slowly", "unhurried"), _SLOWER),
    **dict.fromkeys(("faster", "fast", "quickly", "quick", "brisk"), _FASTER),
    **dict.fromkeys(("calm", "calmly", "gentle", "gently", "soft", "softly"), _CALM),
    **dict.fromkeys(("urgent", "urgently", "tense", "hurried"), _URGENT),
    **dict.fromkeys(("whisper", "whispered", "whispering", "hushed"), _WHISPER),
    **dict.fromkeys(("loud", "loudly", "shout", "shouted"), _LOUD),
    **dict.fromkeys(("sad", "sadly", "somber", "sombre"), _SAD),
    **dict.fromkeys(("excited", "happy", "cheerful", "energetic"), _EXCITED),
}

_INTENSIFIERS = {
    "a bit": 0.5,
    "a little": 0.5,
    "slightly": 0.5,
    "very": 1.5,
    "much": 1.5,
    "really": 1.5,
    "a lot": 1.5,
}

#: Words that carry no direction and are not worth reporting as ignored.
_FILLER = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "more",
        "less",
        "make",
        "it",
        "this",
        "that",
        "line",
        "be",
        "sound",
        "sounds",
        "please",
        "say",
        "read",
        "with",
        "than",
        "so",
        "too",
        "bit",
        "little",
        "lot",
        "of",
        "in",
        "its",
    ]
)

_TOKEN = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)


def _tokens(note: str) -> list[str]:
    words = [w.lower() for w in _TOKEN.findall(note)]
    tokens: list[str] = []
    i = 0
    while i < len(words):
        pair = " ".join(words[i : i + 2])
        if pair in _INTENSIFIERS:
            tokens.append(pair)
            i += 2
        else:
            tokens.append(words[i])
            i += 1
    return tokens


def compile_rules(note: str) -> Direction:
    """Compile ``note`` with the vocabulary above."""
    length = 1.0
    noises: list[float] = []
    no_compression = False
    tones: list[str] = []
    applied: list[str] = []
    ignored: list[str] = []
    strength = 1.0
    pending: str | None = None

    for token in _tokens(note):
        if token in _INTENSIFIERS:
            strength, pending = _INTENSIFIERS[token], token
            continue
        effect = VOCABULARY.get(token)
        if effect is None:
            if token not in _FILLER:
                ignored.append(token)
            continue
        length *= 1.0 + (effect.length - 1.0) * strength
        if effect.noise is not None:
            noises.append(effect.noise)
        no_compression |= effect.no_compression
        if effect.tone and effect.tone not in tones:
            tones.append(effect.tone)
        applied.append(f"{pending} {token}" if pending else token)
        strength, pending = 1.0, None

    if not applied:
        return Direction(
            instruct=note.strip() or None, ignored=ignored, compiler="rules"
        )
    return Direction(
        rate=1.0 if no_compression else None,
        length_scale=length if abs(length - 1.0) > 1e-9 else None,
        noise_scale=sum(noises) / len(noises) if noises else None,
        tone=", ".join(tones) or None,
        instruct=note.strip(),
        applied=applied,
        ignored=ignored,
        compiler="rules",
    )
