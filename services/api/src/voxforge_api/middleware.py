"""Request tracing, mounted only when observability is on.

Why this exists rather than only tracing jobs: jobs run in the worker, and
`/v1/debug/traces` reads the backend's span buffer. Without instrumenting the
backend itself the endpoint would answer every question with an empty list --
a debug surface that is always empty is worse than no debug surface, because
it looks like an answer.

What it does cover is a real question: which requests are slow, and by how
much. The synchronous synthesis and transcription routes that predate M4 do
their work in this process, and they are exactly the ones worth timing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Request, Response

from voxforge_core.telemetry.spans import span

__all__ = ["trace_requests"]

#: Paths that would trace themselves. Scraping /metrics every fifteen seconds
#: would fill a 512-span ring with scrapes and evict everything worth reading.
_UNTRACED = frozenset({"/metrics", "/v1/debug/traces", "/healthz"})


async def trace_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Record one span per request.

    The route template is used as the span name where FastAPI has resolved one,
    so a thousand calls to different job ids group under one name instead of
    producing a thousand distinct ones.
    """
    if request.url.path in _UNTRACED:
        return await call_next(request)

    with span(
        f"{request.method} {request.url.path}",
        **{"http.method": request.method, "http.path": request.url.path},
    ) as active:
        response = await call_next(request)
        active.set_attribute("http.status_code", response.status_code)
        return response
