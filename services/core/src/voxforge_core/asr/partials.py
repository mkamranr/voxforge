"""Turning repeated whole-window transcriptions into a stable growing transcript.

Whisper is not a streaming model. Live partials are produced by re-transcribing
a sliding window of recent audio, which means consecutive hypotheses overlap and
disagree — the model revises what it thought it heard as more context arrives.
Showing each raw hypothesis would make text flicker and rewrite itself.

The approach is **local agreement**: text is committed only once two consecutive
hypotheses agree on it. Anything past that point is shown as tentative and may
change. It is a deliberate latency-for-stability trade — a word appears one
window later than the model first guessed it, and having appeared, it stays put.

Pure functions and a small state machine, so the behaviour that matters is
testable without audio, a model, or a clock.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = ["PartialAssembler", "PartialUpdate", "normalise_for_comparison", "tokenise"]

_WORD = re.compile(r"\S+")
_PUNCTUATION = re.compile(r"[^\w\s']", re.UNICODE)


def tokenise(text: str) -> list[str]:
    """Split into whitespace-delimited tokens, preserving each verbatim."""
    return _WORD.findall(text)


def normalise_for_comparison(token: str) -> str:
    """Fold a token for agreement testing only.

    Whisper revises punctuation and capitalisation constantly as context
    arrives -- "hello" becomes "Hello," once it decides a sentence started.
    Comparing raw tokens would treat that as disagreement and never commit
    anything. The *committed* text keeps the original token; only the
    comparison is folded.
    """
    return _PUNCTUATION.sub("", token).casefold()


@dataclass(frozen=True, slots=True)
class PartialUpdate:
    """The state of the transcript after one hypothesis."""

    #: Text two consecutive hypotheses agreed on. Will not change.
    committed: str
    #: The rest of the newest hypothesis. May be revised or withdrawn.
    tentative: str
    #: True when this update added committed words.
    advanced: bool

    @property
    def display(self) -> str:
        """Everything to show, committed and tentative together."""
        return f"{self.committed} {self.tentative}".strip()


@dataclass
class PartialAssembler:
    """Accumulates hypotheses into a stable transcript.

    Args:
        agreement: How many consecutive hypotheses must agree before text is
            committed. Two is the usual choice and the default: one commits
            immediately and flickers, three adds a window of latency for very
            little extra stability.
    """

    agreement: int = 2
    _committed: list[str] = field(default_factory=list)
    _history: list[list[str]] = field(default_factory=list)

    @property
    def committed_text(self) -> str:
        """Text that has been agreed and will not change."""
        return " ".join(self._committed)

    def push(self, hypothesis: str) -> PartialUpdate:
        """Feed in the newest whole-window transcription."""
        tokens = tokenise(hypothesis)

        # The hypothesis covers the whole window, including what is already
        # committed, so the new material starts after the committed prefix.
        # Matching on folded tokens because the model rewrites punctuation.
        start = self._committed_prefix_length(tokens)
        fresh = tokens[start:]

        self._history.append(fresh)
        if len(self._history) > self.agreement:
            self._history.pop(0)

        newly_committed: list[str] = []
        if len(self._history) >= self.agreement:
            agreed = self._common_prefix(self._history)
            if agreed:
                # The spelling kept is the one from the hypothesis that
                # confirmed the agreement -- not from any later one. Once text
                # is committed it is never revised, so a capital letter or a
                # comma the model adds two windows later does not reach it.
                #
                # That is the cost of stability, and it is the right side of
                # the trade for dictation: a transcript that silently rewrites
                # words the user has already read is worse than one with
                # slightly flatter punctuation. Callers that want the model's
                # best final punctuation should re-transcribe the whole
                # recording once it ends rather than expect this to backfill.
                newly_committed = fresh[: len(agreed)]
                self._committed.extend(newly_committed)
                self._history = [entry[len(agreed) :] for entry in self._history]
                fresh = fresh[len(agreed) :]

        return PartialUpdate(
            committed=self.committed_text,
            tentative=" ".join(fresh),
            advanced=bool(newly_committed),
        )

    def finish(self, hypothesis: str | None = None) -> str:
        """Commit everything and return the final transcript.

        Called when audio stops. At that point there is no more context coming,
        so holding text back for agreement would just discard it.
        """
        if hypothesis is not None:
            tokens = tokenise(hypothesis)
            start = self._committed_prefix_length(tokens)
            self._committed.extend(tokens[start:])
        elif self._history:
            self._committed.extend(self._history[-1])

        self._history.clear()
        return self.committed_text

    def reset(self) -> None:
        """Start a new transcript."""
        self._committed.clear()
        self._history.clear()

    # -- internals ------------------------------------------------------------

    def _committed_prefix_length(self, tokens: list[str]) -> int:
        """How many leading tokens of ``tokens`` are already committed.

        Compares from the end of the committed text backwards, because a
        sliding window eventually drops the *beginning* of the transcript: the
        hypothesis then starts partway through what is already committed rather
        than at its start.
        """
        if not self._committed:
            return 0

        folded_committed = [normalise_for_comparison(t) for t in self._committed]
        folded_new = [normalise_for_comparison(t) for t in tokens]

        # Longest suffix of committed that is a prefix of the hypothesis.
        limit = min(len(folded_committed), len(folded_new))
        for overlap in range(limit, 0, -1):
            if folded_committed[-overlap:] == folded_new[:overlap]:
                return overlap
        return 0

    @staticmethod
    def _common_prefix(hypotheses: list[list[str]]) -> list[str]:
        """Longest token prefix all hypotheses agree on, compared folded."""
        if not hypotheses or any(not entry for entry in hypotheses):
            return []

        shortest = min(len(entry) for entry in hypotheses)
        agreed: list[str] = []
        for index in range(shortest):
            folded = {normalise_for_comparison(entry[index]) for entry in hypotheses}
            if len(folded) != 1:
                break
            agreed.append(hypotheses[-1][index])
        return agreed
