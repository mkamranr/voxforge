"""Rules-based transcript cleanup.

The part of cleanup that needs no model, no endpoint, and no network. Whisper
already punctuates and capitalises, so what remains is the stuff a listener
notices and a model does not remove: filler words, stutters, and proper nouns
the model reliably mishears.

Everything here is a pure function over text. That matters because cleanup runs
on the user's words -- a bug that eats a sentence is worse than no cleanup at
all -- and pure functions are the kind that can be tested exhaustively.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from voxforge_core.audio.segmentation import ends_with_abbreviation

__all__ = ["CleanupResult", "CleanupRules", "apply_rules"]

#: Standalone filler words, removed when they sit alone between boundaries.
#: Deliberately short. "like" and "so" are real words far more often than they
#: are filler, and removing them would corrupt ordinary sentences -- the kind of
#: over-reach that makes people turn cleanup off entirely.
DEFAULT_FILLERS: tuple[str, ...] = (
    "um",
    "uh",
    "erm",
    "uhh",
    "umm",
    "hmm",
    "mm",
    "er",
)

_SENTENCE_START = re.compile(r"(^|[.!?]\s+)([a-z])")
_REPEATED_WORD = re.compile(r"\b(\w+)(\s+\1\b)+", re.IGNORECASE)
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.!?;:])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_MULTI_PUNCT = re.compile(r"([,.!?;:])\1+")


@dataclass(frozen=True, slots=True)
class CleanupRules:
    """What the rules pass should do.

    Every option defaults to the conservative choice. Cleanup that surprises
    someone is cleanup they disable.
    """

    remove_fillers: bool = True
    fillers: tuple[str, ...] = DEFAULT_FILLERS
    #: Collapse "the the cat" to "the cat". Off by default: legitimate
    #: repetition exists ("had had", "that that"), and a transcript that
    #: silently drops a word the speaker said is worse than a clumsy one.
    collapse_repeats: bool = False
    #: Case-sensitive replacements applied to whole words only, for names and
    #: jargon a model reliably mishears.
    replacements: dict[str, str] = field(default_factory=dict)
    normalise_whitespace: bool = True
    recapitalise_sentences: bool = True


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """What the rules pass changed."""

    text: str
    #: Counts by rule, so the UI can say what happened rather than presenting
    #: silently altered text.
    changes: dict[str, int]

    @property
    def changed(self) -> bool:
        """Whether any rule altered the text."""
        return any(count > 0 for count in self.changes.values())


def _remove_fillers(text: str, fillers: tuple[str, ...]) -> tuple[str, int]:
    """Drop standalone filler words, leaving punctuation intact."""
    if not fillers:
        return text, 0

    # Word boundaries on both sides, and an optional trailing comma, because
    # Whisper writes "um," far more often than a bare "um".
    pattern = re.compile(
        rf"\b(?:{'|'.join(re.escape(f) for f in fillers)})\b,?",
        re.IGNORECASE,
    )
    cleaned, count = pattern.subn("", text)
    return cleaned, count


def _apply_replacements(text: str, replacements: dict[str, str]) -> tuple[str, int]:
    """Replace whole words only.

    Whole words matter: someone correcting "voxforge" to "VoxForge" does not
    want "voxforged" mangled, and a substring replace would do exactly that.
    """
    total = 0
    for wrong, right in replacements.items():
        if not wrong.strip():
            continue
        pattern = re.compile(rf"\b{re.escape(wrong)}\b")
        text, count = pattern.subn(right.replace("\\", r"\\"), text)
        total += count
    return text, total


def _tidy_whitespace(text: str) -> str:
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = _MULTI_PUNCT.sub(r"\1", text)
    text = _MULTI_SPACE.sub(" ", text)
    # Collapse blank lines to at most one, preserving deliberate paragraphs.
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def _recapitalise(text: str) -> tuple[str, int]:
    """Capitalise after a sentence terminator.

    Removing a leading "um" leaves a lowercase word where a sentence now
    starts, so this repairs what filler removal breaks rather than being a
    general grammar pass.

    Abbreviations are skipped using the same list the sentence splitter uses.
    Without it, "the meeting is at 9 a.m. tomorrow" becomes "... 9 a.m.
    Tomorrow" -- a full stop that ends a word, not a sentence.
    """
    count = 0

    def upper(match: re.Match[str]) -> str:
        nonlocal count
        preceding = text[: match.start(2)]
        if match.group(1) and ends_with_abbreviation(preceding):
            return match.group(0)
        count += 1
        return f"{match.group(1)}{match.group(2).upper()}"

    return _SENTENCE_START.sub(upper, text), count


def apply_rules(text: str, rules: CleanupRules | None = None) -> CleanupResult:
    """Run the rules pass.

    Never raises and never returns empty text for non-empty input: if the rules
    would strip everything -- a recording of nothing but "um, um, um" -- the
    original is returned instead. Losing a transcript to a tidying step is not
    a trade worth making.
    """
    active = rules or CleanupRules()
    original = text
    changes: dict[str, int] = {}

    if active.remove_fillers:
        text, removed = _remove_fillers(text, active.fillers)
        changes["fillers_removed"] = removed

    if active.replacements:
        text, replaced = _apply_replacements(text, active.replacements)
        changes["replacements"] = replaced

    if active.collapse_repeats:
        text, collapsed = _REPEATED_WORD.subn(r"\1", text)
        changes["repeats_collapsed"] = collapsed

    if active.normalise_whitespace:
        text = _tidy_whitespace(text)

    if active.recapitalise_sentences:
        text, recased = _recapitalise(text)
        changes["recapitalised"] = recased

    if original.strip() and not text.strip():
        return CleanupResult(text=original, changes={"reverted_empty_result": 1})

    return CleanupResult(text=text, changes=changes)
