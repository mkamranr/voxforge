"""Tracing that stays in this process.

A bounded ring buffer of finished spans, readable over the API. That is enough
to answer the question a multi-stage job actually raises -- "where did the nine
minutes go?" -- which a log line per stage cannot: a log records that a stage
happened, a span records what it cost and what nested inside it.

No exporter, no collector, no endpoint (ADR-017). Spans are lost on restart,
which is fine for a debugging aid and would not be for the durable event log
they sit alongside. The two are separate on purpose.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

__all__ = [
    "MAX_SPANS",
    "RecordedSpan",
    "configure_tracing",
    "recent_spans",
    "reset_spans",
    "span",
]

#: How many finished spans are kept. A long dub produces one per stage plus one
#: per item, so a few hundred covers several recent jobs. Bounded because an
#: unbounded buffer in a process that runs for days is a leak with a friendly
#: name.
MAX_SPANS = 512

_TRACER_NAME = "voxforge"

_buffer: deque[RecordedSpan] = deque(maxlen=MAX_SPANS)
_lock = threading.Lock()
_configured = False


@dataclass(frozen=True, slots=True)
class RecordedSpan:
    """One finished span, flattened for reading."""

    name: str
    trace_id: str
    span_id: str
    parent_id: str | None
    start_ns: int
    end_ns: int
    status: str
    attributes: dict[str, Any]

    @property
    def duration_ms(self) -> float:
        """How long it took. The number the buffer exists to provide."""
        return (self.end_ns - self.start_ns) / 1_000_000


class _RingExporter(SpanExporter):
    """Writes finished spans into the in-memory ring.

    A SpanExporter by interface only. It implements the class the SDK expects
    so a standard span processor can drive it; the name is OpenTelemetry's, and
    nothing here exports anything anywhere.
    """

    def export(self, spans: Any) -> SpanExportResult:
        """Record spans. Never fails -- a debugging aid must not break a job."""
        with _lock:
            for finished in spans:
                _buffer.append(_flatten(finished))
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        """Nothing to flush. There is nowhere for it to go."""

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        """Always already flushed."""
        return True


def _flatten(finished: ReadableSpan) -> RecordedSpan:
    context = finished.get_span_context()
    parent = finished.parent
    # A finished span always has a context; the SDK types it optional because
    # the same method exists on the non-recording span. Zeroes rather than a
    # raise: a debugging aid must never be the thing that fails.
    trace_id = context.trace_id if context is not None else 0
    span_id = context.span_id if context is not None else 0
    return RecordedSpan(
        name=finished.name,
        trace_id=format(trace_id, "032x"),
        span_id=format(span_id, "016x"),
        parent_id=format(parent.span_id, "016x") if parent is not None else None,
        start_ns=finished.start_time or 0,
        end_ns=finished.end_time or 0,
        status=finished.status.status_code.name,
        attributes=dict(finished.attributes or {}),
    )


def configure_tracing() -> None:
    """Install the in-process tracer provider. Idempotent.

    ``SimpleSpanProcessor`` rather than the batching one: the batcher runs a
    background thread and holds spans for up to five seconds, which for a
    buffer whose only reader is a debug endpoint means the most interesting
    span -- the one from the job that just failed -- is the one not there yet.
    """
    global _configured
    if _configured:
        return

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(_RingExporter()))
    trace.set_tracer_provider(provider)
    _configured = True


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """Time a block of work.

    A no-op when tracing was never configured, which is the default: the API
    only calls ``configure_tracing`` behind the observability flag, and the
    global provider is otherwise OpenTelemetry's own do-nothing one.
    """
    tracer = trace.get_tracer(_TRACER_NAME)
    with tracer.start_as_current_span(name) as active:
        for key, value in attributes.items():
            if value is not None:
                active.set_attribute(key, value)
        yield active


def recent_spans(limit: int = 100) -> list[RecordedSpan]:
    """The most recently finished spans, newest last."""
    with _lock:
        return list(_buffer)[-limit:]


def reset_spans() -> None:
    """Empty the buffer. For tests, and for a user starting a fresh capture."""
    with _lock:
        _buffer.clear()
