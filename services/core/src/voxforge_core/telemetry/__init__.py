"""Spans, metrics, and structured logs -- none of which leave the machine.

See docs/decisions/ADR-017-observability.md. The short version: the
OpenTelemetry SDK and prometheus-client are here, and **no OTLP exporter is**.
That is a stronger guarantee than a disabled one and cheaper to keep true --
a setting that could transmit has to be verified off, whereas absent code has
nothing to verify. ``scripts/ci-local.sh`` greps for an exporter and fails if
one appears.
"""

from voxforge_core.telemetry import metrics
from voxforge_core.telemetry.collector import JobStoreCollector
from voxforge_core.telemetry.logs import configure_logging
from voxforge_core.telemetry.metrics import (
    METRICS_CONTENT_TYPE,
    render_metrics,
    reset_metrics,
)
from voxforge_core.telemetry.spans import (
    RecordedSpan,
    configure_tracing,
    recent_spans,
    span,
)

__all__ = [
    "METRICS_CONTENT_TYPE",
    "JobStoreCollector",
    "RecordedSpan",
    "configure_logging",
    "configure_tracing",
    "metrics",
    "recent_spans",
    "render_metrics",
    "reset_metrics",
    "span",
]
