"""Optional transcript cleanup over an OpenAI-compatible endpoint.

ADR-014. The expected server is vLLM or Ollama on the same machine or the same
network, and the design leans that way -- but this module cannot assume it, so
it behaves as though the endpoint might be anywhere and lets the classifier
decide what the user is told.

Two properties matter more than anything else here:

- **The transcript is never lost.** Every failure path returns the original
  text. A tidying step that can destroy the thing it was tidying is not worth
  having, whatever it does when it works.
- **The credential never leaks.** Not into logs, not into exceptions, not into
  the string representation of any object defined here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx2 as httpx

from voxforge_core.cleanup.endpoint import EndpointTier, classify_endpoint

__all__ = [
    "CleanupEndpointConfig",
    "EndpointCleanupResult",
    "EndpointError",
    "clean_via_endpoint",
    "complete_chat",
    "discover_local_servers",
    "redact",
]

#: Servers to probe on first setup, so the local path is a choice from a list
#: rather than a URL to type correctly (ADR-014).
KNOWN_LOCAL_SERVERS: tuple[tuple[str, str], ...] = (
    ("Ollama", "http://127.0.0.1:11434/v1"),
    ("vLLM", "http://127.0.0.1:8000/v1"),
    ("LM Studio", "http://127.0.0.1:1234/v1"),
)

_SYSTEM_PROMPT = (
    "You clean up speech-to-text transcripts. Fix obvious recognition errors, "
    "punctuation, and capitalisation. Do not summarise, rephrase, translate, "
    "answer questions, or add anything the speaker did not say. Return only "
    "the corrected transcript."
)


def redact(text: str, secret: str | None) -> str:
    """Remove a credential from a string.

    Applied to everything that could reach a log or an error message. A key
    that appears once in a traceback is a key that has to be rotated.
    """
    if not secret or len(secret) < 4:
        return text
    return text.replace(secret, "***redacted***")


@dataclass(frozen=True)
class CleanupEndpointConfig:
    """Where to send transcripts, and how.

    Not a slots dataclass, because ``__repr__`` is overridden below and the
    override is the point.
    """

    base_url: str
    model: str
    #: Optional. Ollama does not use one and vLLM usually does not.
    api_key: str | None = None
    #: Bounded and short. ADR-014: a cleanup step that hangs is worse than one
    #: that does not run.
    timeout_seconds: float = 30.0
    extra_headers: dict[str, str] = field(default_factory=dict)

    @property
    def tier(self) -> EndpointTier:
        """Where this endpoint sits, per ADR-014's classifier."""
        return classify_endpoint(self.base_url)

    def __repr__(self) -> str:
        """Never print the key.

        The default dataclass repr would put it in every log line that
        formats a config, in every exception that carries one, and in every
        debugger session someone screenshots.
        """
        held = "set" if self.api_key else "unset"
        return (
            f"CleanupEndpointConfig(base_url={self.base_url!r}, "
            f"model={self.model!r}, api_key=<{held}>, tier={self.tier.value})"
        )


@dataclass(frozen=True, slots=True)
class EndpointCleanupResult:
    """What the endpoint returned, or why it did not."""

    text: str
    #: False when the original text was returned unchanged after a failure.
    applied: bool
    #: Present when something went wrong. Already redacted.
    error: str | None = None


def clean_via_endpoint(
    text: str,
    config: CleanupEndpointConfig,
    *,
    client: httpx.Client | None = None,
) -> EndpointCleanupResult:
    """Send a transcript for cleanup, falling back to the original.

    Never raises. Every failure -- unreachable host, timeout, HTTP error,
    malformed body, a model that returns nothing -- yields the original text
    with an explanation attached.

    Args:
        text: The transcript to clean.
        config: Where to send it, and how.
        client: Injected in tests. Owned and closed by the caller when supplied.
    """
    if not text.strip():
        return EndpointCleanupResult(text=text, applied=False)

    headers = {"Content-Type": "application/json", **config.extra_headers}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    payload = {
        "model": config.model,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        # Deterministic: a cleanup pass that returns something different each
        # time it runs is impossible to trust or to test.
        "temperature": 0.0,
        "stream": False,
    }

    owns_client = client is None
    active = client or httpx.Client(timeout=config.timeout_seconds)

    try:
        response = active.post(
            _chat_url(config.base_url), headers=headers, json=payload
        )
        if response.status_code >= 400:
            return _failed(text, f"HTTP {response.status_code}", config)

        cleaned = _extract_message(response.json())
        if cleaned is None or not cleaned.strip():
            # A model that returns nothing has not cleaned anything, and
            # accepting an empty string here would delete the transcript.
            return _failed(text, "the endpoint returned no text", config)

        return EndpointCleanupResult(text=cleaned.strip(), applied=True)

    except httpx.TimeoutException:
        return _failed(text, f"timed out after {config.timeout_seconds:g}s", config)
    except httpx.HTTPError as error:
        return _failed(text, f"could not reach the endpoint: {error}", config)
    except (json.JSONDecodeError, ValueError, KeyError, TypeError) as error:
        return _failed(text, f"unexpected response: {error}", config)
    finally:
        if owns_client:
            active.close()


class EndpointError(RuntimeError):
    """A chat completion that did not produce text. The message is redacted."""


def complete_chat(
    messages: list[dict[str, str]],
    config: CleanupEndpointConfig,
    *,
    client: httpx.Client | None = None,
) -> str:
    """One deterministic chat completion, returning the assistant's text.

    For callers that need the reply rather than a fallback: ADR-019's reflect
    and adapt passes, whose caller already decides what a failure means.
    Raises :class:`EndpointError` for every failure, with the credential
    redacted from its message.
    """
    headers = {"Content-Type": "application/json", **config.extra_headers}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": 0.0,
        "stream": False,
    }

    owns_client = client is None
    active = client or httpx.Client(timeout=config.timeout_seconds)
    try:
        response = active.post(
            _chat_url(config.base_url), headers=headers, json=payload
        )
        if response.status_code >= 400:
            raise EndpointError(f"HTTP {response.status_code}")
        text = _extract_message(response.json())
        if text is None or not text.strip():
            raise EndpointError("the endpoint returned no text")
        return text.strip()
    except httpx.TimeoutException as error:
        raise EndpointError(f"timed out after {config.timeout_seconds:g}s") from error
    except httpx.HTTPError as error:
        raise EndpointError(
            redact(f"could not reach the endpoint: {error}", config.api_key)
        ) from error
    except (json.JSONDecodeError, ValueError, KeyError, TypeError) as error:
        raise EndpointError(
            redact(f"unexpected response: {error}", config.api_key)
        ) from error
    finally:
        if owns_client:
            active.close()


def _failed(
    text: str, reason: str, config: CleanupEndpointConfig
) -> EndpointCleanupResult:
    return EndpointCleanupResult(
        text=text, applied=False, error=redact(reason, config.api_key)
    )


def _chat_url(base_url: str) -> str:
    """Build the chat-completions URL, tolerating a trailing slash or `/v1`."""
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/chat/completions"):
        return trimmed
    return f"{trimmed}/chat/completions"


def _extract_message(body: Any) -> str | None:
    """Pull the assistant message out of an OpenAI-shaped response."""
    if not isinstance(body, dict):
        return None
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, dict):
        return None
    message = first.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    return content if isinstance(content, str) else None


def discover_local_servers(
    *, client: httpx.Client | None = None, timeout: float = 1.0
) -> list[tuple[str, str, list[str]]]:
    """Probe the usual local ports, returning (name, url, models) for each.

    Short timeout and loopback only: this runs when settings open, and it must
    not stall the UI or touch anything beyond this machine.
    """
    owns_client = client is None
    active = client or httpx.Client(timeout=timeout)
    found: list[tuple[str, str, list[str]]] = []

    try:
        for name, url in KNOWN_LOCAL_SERVERS:
            try:
                response = active.get(f"{url.rstrip('/')}/models")
                if response.status_code != 200:
                    continue
                body = response.json()
            except (httpx.HTTPError, ValueError):
                continue

            data = body.get("data") if isinstance(body, dict) else None
            models = (
                [
                    str(entry["id"])
                    for entry in data
                    if isinstance(entry, dict) and "id" in entry
                ]
                if isinstance(data, list)
                else []
            )
            found.append((name, url, models))
    finally:
        if owns_client:
            active.close()

    return found
