"""The reflect and adapt passes, over ADR-014's OpenAI-compatible endpoint.

ADR-019's chain: the local engine translates literally, and when an endpoint
is configured, it critiques that translation and then rewrites it for speech.
This module is the endpoint side. It raises on every failure, because the
chain (``translate_segment``) already decides what a failure means -- keep the
literal and record why -- and a second fallback here would hide which pass
failed.

The endpoint is the one the user configured and acknowledged for transcript
cleanup (ADR-014). Dub segments are transcripts, so the same acknowledgement
covers them, and one endpoint setting rather than two means the user cannot
believe they turned something off that is still sending text.
"""

from __future__ import annotations

from pathlib import Path

import httpx2 as httpx

from voxforge_core.cleanup.client import CleanupEndpointConfig, complete_chat
from voxforge_core.cleanup.settings import CredentialStore, load_settings

__all__ = ["EndpointReviewer", "reviewer_from_settings"]

_CRITIQUE_PROMPT = (
    "You review translations that will be spoken in a dubbed video. You are "
    "given a line in its original language and a literal machine translation "
    "into {target}. List, briefly, what is wrong with the translation as a "
    "spoken line: meaning that changed, phrasing no native speaker would use, "
    "the wrong register, or a line much longer than the original. If nothing "
    "is wrong, reply exactly: No issues. Do not write a corrected version."
)

_ADAPT_PROMPT = (
    "You adapt translations for dubbing. Rewrite the translation into {target} "
    "so it fixes the problems in the critique and sounds natural when spoken. "
    "Keep the meaning of the original line.{budget} Return only the rewritten "
    "line, with no quotation marks and no commentary."
)


def _strip_quotes(text: str) -> str:
    """Models often wrap a one-line answer in quotes despite being asked not to."""
    pairs = {'"': '"', "'": "'", "“": "”", "«": "»", "„": "“"}
    if len(text) >= 2 and pairs.get(text[0]) == text[-1]:
        return text[1:-1].strip()
    return text


class EndpointReviewer:
    """Critique and adapt through one configured endpoint."""

    def __init__(
        self, config: CleanupEndpointConfig, *, client: httpx.Client | None = None
    ) -> None:
        """Use ``config``; ``client`` is injected in tests and owned by them."""
        self.config = config
        self._client = client

    def __repr__(self) -> str:
        """The config's own repr, which never prints the key."""
        return f"EndpointReviewer({self.config!r})"

    def chat(self, messages: list[dict[str, str]]) -> str:
        """One completion from the same endpoint, for other compilers to share.

        ADR-024's direction compiler uses it, so a note reaches only the
        endpoint the user already acknowledged for transcript text.
        """
        return complete_chat(messages, self.config, client=self._client)

    def critique(self, source: str, literal: str, target: str) -> str:
        """What is wrong with ``literal`` as a spoken rendering of ``source``."""
        return complete_chat(
            [
                {"role": "system", "content": _CRITIQUE_PROMPT.format(target=target)},
                {
                    "role": "user",
                    "content": f"Original:\n{source}\n\nTranslation:\n{literal}",
                },
            ],
            self.config,
            client=self._client,
        )

    def adapt(
        self,
        source: str,
        literal: str,
        critique: str,
        target: str,
        max_chars: int | None,
        tone: str | None = None,
    ) -> str:
        """Rewrite ``literal`` in light of ``critique``, in ``tone`` if given.

        ``max_chars`` is asked for, not enforced. The lint panel reports a line
        over budget and the fit stage measures the audio; truncating here would
        cut words out of a sentence.
        """
        budget = f" Use at most {max_chars} characters." if max_chars else ""
        if tone:
            budget += f" Make it sound {tone}."
        adapted = complete_chat(
            [
                {
                    "role": "system",
                    "content": _ADAPT_PROMPT.format(target=target, budget=budget),
                },
                {
                    "role": "user",
                    "content": (
                        f"Original:\n{source}\n\nTranslation:\n{literal}\n\n"
                        f"Critique:\n{critique}"
                    ),
                },
            ],
            self.config,
            client=self._client,
        )
        return _strip_quotes(adapted)


def reviewer_from_settings(data_dir: Path) -> EndpointReviewer | None:
    """The configured reviewer, or None when there is not one to use.

    None unless the endpoint is enabled, complete, and the user acknowledged
    *this* URL (ADR-014 rule 2). An endpoint changed since it was acknowledged
    is not used until it is acknowledged again.
    """
    settings = load_settings(data_dir)
    if not (settings.enabled and settings.base_url and settings.model):
        return None
    if settings.acknowledged_url != settings.base_url:
        return None
    return EndpointReviewer(
        CleanupEndpointConfig(
            base_url=settings.base_url,
            model=settings.model,
            api_key=CredentialStore(data_dir).get(),
        )
    )
