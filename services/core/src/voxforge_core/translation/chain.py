"""Translate, reflect, adapt -- with the reflection optional.

Spec §8 describes three passes: translate literally, critique that, then
produce an adapted version the critique justifies. Spec §1 says the core
workflow needs no API key. Both hold only because the first pass runs on a
local engine and the other two are an upgrade over it (ADR-019).

Two failure modes are handled differently on purpose. The **local engine
failing is fatal** -- there is nothing below it to fall back to. The
**endpoint failing is not**, because losing forty minutes of pipeline to one
HTTP error on an optional quality pass would be the wrong trade. When it fails
the literal translation stands and the reason is recorded, so the interface can
say the output was degraded rather than quietly showing worse text.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = ["Coverage", "Reviewer", "Translation", "Translator", "translate_segment"]


class Translator(Protocol):
    """The local NMT engine. Always present, and never optional."""

    def translate(self, text: str, source: str | None, target: str) -> str:
        """Translate ``text`` into ``target``, detecting the source if None."""
        ...


@runtime_checkable
class Coverage(Protocol):
    """A translator that can say in advance whether a direction will work.

    Optional, so a stub translator in a test need not implement it. The dub
    job asks at stage 1 when the translator offers it.
    """

    def covers(self, source: str | None, target: str) -> str | None:
        """Why ``source`` -> ``target`` cannot be translated, or None."""
        ...


class Reviewer(Protocol):
    """The optional endpoint that runs the reflect and adapt passes."""

    def critique(self, source: str, literal: str, target: str) -> str:
        """Say what is wrong with ``literal`` as a translation of ``source``."""
        ...

    def adapt(
        self,
        source: str,
        literal: str,
        critique: str,
        target: str,
        max_chars: int | None,
        tone: str | None = None,
    ) -> str:
        """Rewrite ``literal`` in light of ``critique``, within ``max_chars``.

        ``tone`` is the register a line's direction asked for (ADR-024).
        """
        ...


@dataclass(frozen=True, slots=True)
class Translation:
    """One segment's translation, and how it was arrived at."""

    literal: str
    critique: str | None = None
    adapted: str | None = None
    #: True only when both extra passes completed. False when no reviewer was
    #: configured *and* when a configured one failed -- the interface tells
    #: those apart by ``chain_error``.
    used_chain: bool = False
    #: Why the chain did not finish, when one was configured and did not.
    chain_error: str | None = None

    @property
    def final(self) -> str:
        """The text to synthesize."""
        return self.adapted if self.adapted is not None else self.literal


def translate_segment(
    text: str,
    source: str | None,
    target: str,
    translator: Translator,
    reviewer: Reviewer | None = None,
    max_chars: int | None = None,
    tone: str | None = None,
) -> Translation:
    """Translate one segment, running the chain when a reviewer is configured.

    ``max_chars`` is the budget the adapted text should fit, so a translated
    line still fits its shot after synthesis -- spec §3's length constraint.
    Exceeding it is not enforced here; the fit stage measures the audio and
    the lint panel reports the subtitle.
    """
    literal = translator.translate(text, source, target)

    if reviewer is None:
        return Translation(literal=literal)

    try:
        critique = reviewer.critique(text, literal, target)
        adapted = reviewer.adapt(text, literal, critique, target, max_chars, tone=tone)
    except Exception as error:
        # Deliberately broad. This is a network call to something the user
        # configured; every way it can fail has the same right answer, which
        # is to keep the dub running on the translation we already have.
        return Translation(literal=literal, chain_error=str(error))

    return Translation(
        literal=literal,
        critique=critique,
        adapted=adapted,
        used_chain=True,
    )
