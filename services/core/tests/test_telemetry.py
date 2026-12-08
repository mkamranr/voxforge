"""Spans, metrics, and JSON logs -- and the guarantee that none of them leave.

ADR-017's central claim is negative: there is no exporter. A negative claim
needs a test that would notice its violation, so the strongest test here is the
one that walks the dependency tree looking for a transport.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from voxforge_core.telemetry.logs import JsonFormatter, configure_logging
from voxforge_core.telemetry.metrics import (
    METRICS_CONTENT_TYPE,
    job_finished,
    job_started,
    observe_stage,
    render_metrics,
    reset_metrics,
)
from voxforge_core.telemetry.spans import (
    MAX_SPANS,
    configure_tracing,
    recent_spans,
    reset_spans,
    span,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def clean() -> None:
    reset_metrics()
    reset_spans()


# -- the negative guarantee ---------------------------------------------------


def test_no_otlp_exporter_is_installed() -> None:
    """ADR-017, checked against the environment rather than the source.

    ``scripts/check-no-exporter.sh`` reads the lockfile and the source; this
    asks the interpreter, which is the thing that would actually be able to
    transmit. A transitive dependency could satisfy the grep and still put an
    exporter on the path.
    """
    import importlib.util

    for module in (
        "opentelemetry.exporter.otlp.proto.http.trace_exporter",
        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter",
    ):
        try:
            found = importlib.util.find_spec(module) is not None
        except ModuleNotFoundError:
            # find_spec raises rather than returning None when a *parent*
            # package is missing, which is the case here: there is no
            # opentelemetry.exporter namespace at all. That is the strongest
            # possible form of the answer.
            found = False
        assert not found, f"{module} is importable; ADR-017 says no exporter ships"


def test_the_exporter_check_script_exists_and_passes() -> None:
    """The guarantee is enforced, not just asserted in a document."""
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash on this machine")
    script = REPO_ROOT / "scripts" / "check-no-exporter.sh"
    assert script.is_file()
    result = subprocess.run(  # noqa: S603
        [bash, script.as_posix()], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


# -- spans --------------------------------------------------------------------


def test_a_span_records_its_duration_and_attributes() -> None:
    configure_tracing()
    reset_spans()

    with span("stage.render", **{"job.id": "abc", "job.kind": "synthesize"}):
        pass

    recorded = recent_spans()
    assert len(recorded) == 1
    assert recorded[0].name == "stage.render"
    assert recorded[0].attributes["job.id"] == "abc"
    assert recorded[0].duration_ms >= 0


def test_nested_spans_keep_their_parent() -> None:
    """A log line says a stage happened; a span says what nested inside it.

    That relationship is the reason for taking the dependency at all.
    """
    configure_tracing()
    reset_spans()

    with span("job"), span("stage.plan"):
        pass

    by_name = {recorded.name: recorded for recorded in recent_spans()}
    assert by_name["stage.plan"].parent_id == by_name["job"].span_id
    assert by_name["job"].parent_id is None


def test_a_span_records_even_when_the_block_raises() -> None:
    """The failing job is the one whose timing matters most."""
    configure_tracing()
    reset_spans()

    with pytest.raises(RuntimeError), span("stage.render"):
        raise RuntimeError("engine died")

    assert [recorded.name for recorded in recent_spans()] == ["stage.render"]


def test_the_buffer_is_bounded() -> None:
    """An unbounded buffer in a process that runs for days is a leak."""
    configure_tracing()
    reset_spans()

    for index in range(MAX_SPANS + 50):
        with span(f"item.{index}"):
            pass

    assert len(recent_spans(limit=MAX_SPANS * 2)) == MAX_SPANS


def test_configuring_twice_does_not_double_record() -> None:
    """Configuring twice must not install a second processor.

    Normal: the worker and the backend both call it, and a second processor
    would write every span twice.
    """
    configure_tracing()
    configure_tracing()
    reset_spans()

    with span("once"):
        pass

    assert len(recent_spans()) == 1


# -- metrics ------------------------------------------------------------------


def test_metrics_render_in_prometheus_format() -> None:
    job_started("synthesize")
    job_finished("synthesize", "succeeded", 12.5)
    observe_stage("synthesize", "render", 9.0)

    body = render_metrics().decode()

    assert 'voxforge_jobs_started_total{kind="synthesize"} 1.0' in body
    assert 'state="succeeded"' in body
    assert 'voxforge_stage_duration_seconds_count{kind="synthesize"' in body
    assert METRICS_CONTENT_TYPE.startswith("text/plain")


def test_the_registry_carries_only_our_metrics() -> None:
    """Our registry, not the library's global one.

    The default also carries process and GC collectors, so a test asserting on
    its output would be asserting on this interpreter's memory usage.
    """
    body = render_metrics().decode()

    assert "python_gc_objects" not in body
    assert "process_resident_memory" not in body


def test_job_duration_buckets_reach_past_an_hour() -> None:
    """The library defaults top out at ten seconds.

    Useless for a job class whose entire point is that it takes minutes; every
    real dub would land in +Inf and the histogram would say nothing.
    """
    job_finished("dub", "succeeded", 400.0)

    body = render_metrics().decode()
    assert 'le="900.0"' in body
    assert 'le="3600.0"' in body


# -- logs ---------------------------------------------------------------------


def test_json_logs_are_one_object_per_line() -> None:
    record = logging.LogRecord(
        "voxforge.worker", logging.INFO, "loop.py", 10, "claimed %s", ("abc",), None
    )

    line = JsonFormatter().format(record)

    payload = json.loads(line)
    assert payload["message"] == "claimed abc"
    assert payload["level"] == "info"
    assert payload["logger"] == "voxforge.worker"


def test_extra_fields_survive_into_the_object() -> None:
    """Structured logging is worthless if the structure is dropped."""
    record = logging.LogRecord(
        "voxforge.worker", logging.INFO, "loop.py", 10, "done", None, None
    )
    record.job_id = "abc123"

    payload = json.loads(JsonFormatter().format(record))

    assert payload["job_id"] == "abc123"


def test_an_unserialisable_field_does_not_break_the_line() -> None:
    """A formatter that throws takes down the thing it was reporting on."""
    record = logging.LogRecord(
        "voxforge.worker", logging.INFO, "loop.py", 10, "done", None, None
    )
    record.weird = object()

    payload = json.loads(JsonFormatter().format(record))

    assert payload["message"] == "done"


def test_configuring_logging_twice_does_not_duplicate_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Repeated configuration must not double every line.

    Being called twice is normal: the backend does it, and so does a worker
    started in-process by a test.
    """
    configure_logging(json_logs=True)
    configure_logging(json_logs=True)

    logging.getLogger("voxforge.test").info("hello")

    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 1
    configure_logging(json_logs=False)


def test_plain_text_is_the_default_shape() -> None:
    """A developer reading a terminal wants text, not JSON."""
    configure_logging(json_logs=False)
    handler = logging.getLogger().handlers[0]

    assert not isinstance(handler.formatter, JsonFormatter)
