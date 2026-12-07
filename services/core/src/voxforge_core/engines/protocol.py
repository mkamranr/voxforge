"""The engine wire protocol: newline-delimited JSON over stdin and stdout.

ADR-011 chose this over gRPC or a JSON-RPC library. The protocol has eight
methods; a schema compiler and a dependency to carry eight messages would be
weight without payoff, and a binary format is unreadable exactly when an engine
is misbehaving and someone needs to see what it was sent.

Audio never travels over this channel. The supervisor names an output path and
the engine writes to it, because base64 in JSON costs a third more bytes and a
copy in each direction for no benefit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "Method",
    "Request",
    "Response",
    "decode_response",
    "encode_request",
]


class Method:
    """The complete method set. Small on purpose."""

    PING = "ping"
    LOAD = "load"
    UNLOAD = "unload"
    SHUTDOWN = "shutdown"

    #: TTS engines.
    SYNTHESIZE = "synthesize"
    #: ASR engines.
    TRANSCRIBE = "transcribe"
    #: MT engines (ADR-019). Text in, text out, so unlike the audio methods it
    #: needs no side channel.
    TRANSLATE = "translate"
    #: Separator engines (ADR-020). Paths in, stems written to the named paths.
    SEPARATE = "separate"
    #: Diarizer engines (ADR-025). A WAV path in, speaker turns out.
    DIARIZE = "diarize"

    ALL = frozenset(
        {
            PING,
            LOAD,
            UNLOAD,
            SHUTDOWN,
            SYNTHESIZE,
            TRANSCRIBE,
            TRANSLATE,
            SEPARATE,
            DIARIZE,
        }
    )


@dataclass(frozen=True, slots=True)
class Request:
    """A call to an engine."""

    id: int
    method: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Response:
    """An engine's reply.

    Errors are values rather than exceptions on the wire: an engine that
    crashes and an engine that refuses a job are different situations, and
    collapsing them loses the distinction the supervisor needs to decide
    whether to restart.
    """

    id: int
    ok: bool
    result: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""

    @property
    def failed(self) -> bool:
        """Convenience inverse of ``ok``, for readable call sites."""
        return not self.ok


def encode_request(request: Request) -> str:
    """Serialise a request, newline included."""
    return (
        json.dumps(
            {"id": request.id, "method": request.method, "params": request.params},
            separators=(",", ":"),
        )
        + "\n"
    )


def decode_response(line: str) -> Response:
    """Parse a reply.

    Malformed output is returned as a failed response rather than raised. An
    engine printing a warning to stdout should degrade to one failed call, not
    take down the caller -- and the raw line is included so the cause is
    visible instead of guessed at.
    """
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as error:
        return Response(
            id=-1,
            ok=False,
            error_code="malformed_response",
            error_message=f"{error}: {line[:200]!r}",
        )

    if not isinstance(payload, dict):
        return Response(
            id=-1,
            ok=False,
            error_code="malformed_response",
            error_message=f"expected an object, got {type(payload).__name__}",
        )

    failure = payload.get("error") or {}
    return Response(
        id=int(payload.get("id", -1)),
        ok=bool(payload.get("ok", False)),
        result=payload.get("result") or {},
        error_code=str(failure.get("code", "")),
        error_message=str(failure.get("message", "")),
    )
