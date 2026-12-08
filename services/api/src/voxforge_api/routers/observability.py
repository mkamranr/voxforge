"""Metrics and recent spans, mounted only when the flag is set.

Both are diagnostic surfaces rather than product features, and both are on the
loopback-only port (spec §7), so reaching them means already being on the
machine. Nothing here transmits anything: ADR-017 keeps the exporter out of the
tree rather than shipping it disabled, and ``scripts/ci-local.sh`` fails if one
appears.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from voxforge_api.access import AccessClass, access
from voxforge_core.telemetry.metrics import METRICS_CONTENT_TYPE, render_metrics
from voxforge_core.telemetry.spans import recent_spans

router = APIRouter(tags=["observability"])


@router.get("/metrics", summary="Prometheus metrics")
@access(AccessClass.ADMINISTRATION)
async def metrics() -> Response:
    """The metric registry in Prometheus text format.

    Not under ``/v1``: scrapers expect ``/metrics``, and versioning a path
    whose consumer is a convention rather than a client would break the
    convention for no gain.
    """
    return Response(content=render_metrics(), media_type=METRICS_CONTENT_TYPE)


@router.get("/v1/debug/traces", summary="Recently finished spans")
@access(AccessClass.ADMINISTRATION)
async def traces(limit: int = 100) -> dict[str, object]:
    """The in-memory span buffer, newest last.

    Under ``/v1/debug`` because the shape is not a contract: it exists to
    answer "where did the nine minutes go" during development, and pinning it
    would make it harder to improve for the one purpose it has.
    """
    spans = recent_spans(limit=min(limit, 500))
    return {
        "count": len(spans),
        "spans": [
            {
                "name": recorded.name,
                "trace_id": recorded.trace_id,
                "span_id": recorded.span_id,
                "parent_id": recorded.parent_id,
                "duration_ms": round(recorded.duration_ms, 3),
                "status": recorded.status,
                "attributes": recorded.attributes,
            }
            for recorded in spans
        ],
    }
