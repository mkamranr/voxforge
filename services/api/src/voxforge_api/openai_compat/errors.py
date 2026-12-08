"""OpenAI's error shape, on the OpenAI-compatible routes only (ADR-027).

``{"error": {"message", "type", "param", "code"}}``: the shape the official
SDKs parse into ``BadRequestError`` and friends. VoxForge's own routes keep
FastAPI's ``{"detail": ...}``; the validation handler below decides by path.
"""

from __future__ import annotations

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

__all__ = [
    "PREFIX",
    "OpenAIError",
    "handle_openai_error",
    "handle_validation_error",
    "invalid",
]

#: Requests under this prefix are answered in OpenAI's shape.
PREFIX = "/v1/audio/"

_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "invalid_request_error",
}


class OpenAIError(Exception):
    """A refusal on an OpenAI-compatible route."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        param: str | None = None,
        code: str | None = None,
    ) -> None:
        """A refusal with OpenAI's fields."""
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.param = param
        self.code = code

    def body(self) -> dict[str, object]:
        """The JSON body."""
        return {
            "error": {
                "message": self.message,
                "type": _TYPES.get(self.status_code, "server_error"),
                "param": self.param,
                "code": self.code,
            }
        }


def invalid(param: str, message: str, code: str = "unsupported_value") -> OpenAIError:
    """A 400 naming ``param``."""
    return OpenAIError(message, param=param, code=code)


async def handle_openai_error(_request: Request, error: Exception) -> Response:
    """Render an :class:`OpenAIError`."""
    if not isinstance(error, OpenAIError):  # pragma: no cover - registered for it
        raise error
    return JSONResponse(error.body(), status_code=error.status_code)


_CODES = {
    "extra_forbidden": "unknown_parameter",
    "missing": "missing_required_parameter",
}


async def handle_validation_error(request: Request, error: Exception) -> Response:
    """OpenAI's shape under :data:`PREFIX`, FastAPI's everywhere else."""
    if not isinstance(error, RequestValidationError):  # pragma: no cover
        raise error
    if not request.url.path.startswith(PREFIX):
        return await request_validation_exception_handler(request, error)
    problems = list(error.errors())
    first = problems[0] if problems else {}
    location = [str(part) for part in first.get("loc", ()) if part != "body"]
    param = ".".join(location) or None
    kind = str(first.get("type", ""))
    if kind == "extra_forbidden":
        message = f"Unrecognized request argument supplied: {param}"
    else:
        message = (
            f"{param}: {first.get('msg', 'invalid value')}"
            if param
            else str(first.get("msg", "invalid request"))
        )
    refusal = OpenAIError(message, param=param, code=_CODES.get(kind, "invalid_value"))
    return JSONResponse(refusal.body(), status_code=400)
