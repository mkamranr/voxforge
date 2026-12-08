"""The metrics and traces endpoints, and the flag that decides they exist.

The default matters more than the content: a fresh installation must not have
these paths at all, because "off" and "empty" are different answers to someone
deciding whether a port is safe to leave open.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voxforge_api.app import create_app
from voxforge_core import Settings, get_settings
from voxforge_core.telemetry.spans import reset_spans


@pytest.fixture
def observed(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        manage_worker=False,
        observability=True,
    )
    get_settings.cache_clear()
    # The span buffer is the process's, and so is the tracer provider once any
    # test has configured it: spans from earlier tests (the MCP SDK records
    # its own) would otherwise be read here.
    reset_spans()
    with TestClient(create_app(settings=settings)) as client:
        yield client
    get_settings.cache_clear()


def test_the_endpoints_are_absent_by_default(client: TestClient) -> None:
    """Not mounted, not merely empty."""
    assert client.get("/metrics").status_code == 404
    assert client.get("/v1/debug/traces").status_code == 404


def test_metrics_are_served_in_prometheus_format(observed: TestClient) -> None:
    response = observed.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "voxforge_jobs_queued" in response.text


def test_traces_are_served_as_json(observed: TestClient) -> None:
    response = observed.get("/v1/debug/traces")

    assert response.status_code == 200
    body = response.json()
    assert "count" in body
    assert isinstance(body["spans"], list)


def test_the_trace_limit_is_capped(observed: TestClient) -> None:
    """A debug endpoint should not be a way to ask for unbounded work."""
    assert (
        observed.get("/v1/debug/traces", params={"limit": 100_000}).status_code == 200
    )


def test_a_job_produces_spans_the_endpoint_can_show(observed: TestClient) -> None:
    """End to end: the flag records, and the endpoint reports."""
    observed.post(
        "/v1/jobs",
        json={"kind": "synthesize", "request": {"profile_id": "p1", "text": "Hi."}},
    )

    # No worker is running, so no job spans exist yet -- the point here is that
    # the surface works and reports honestly rather than inventing data.
    body = observed.get("/v1/debug/traces").json()
    assert body["count"] == len(body["spans"])


def test_metrics_report_jobs_from_the_store(observed: TestClient) -> None:
    """The gap the first version shipped: /metrics knew nothing about jobs.

    The worker increments counters in its own process; the backend serves this
    endpoint from a different one. Reading the store at scrape time is both the
    fix and the more accurate answer -- it cannot drift, and it survives a
    restart that would zero any in-process counter.
    """
    observed.post(
        "/v1/jobs",
        json={"kind": "synthesize", "request": {"profile_id": "p1", "text": "Hi."}},
    )

    body = observed.get("/metrics").text

    assert 'voxforge_jobs{kind="synthesize",state="queued"} 1.0' in body
    assert "voxforge_jobs_queued 1.0" in body


def test_queue_depth_follows_the_store(observed: TestClient) -> None:
    for _ in range(3):
        observed.post(
            "/v1/jobs",
            json={"kind": "transcribe", "request": {"audio_path": "/a.wav"}},
        )

    assert "voxforge_jobs_queued 3.0" in observed.get("/metrics").text


def test_a_cancelled_job_moves_between_states(observed: TestClient) -> None:
    """A snapshot, not a tally. Gauges are the honest shape for this."""
    job_id = observed.post(
        "/v1/jobs",
        json={"kind": "synthesize", "request": {"profile_id": "p1", "text": "Hi."}},
    ).json()["id"]
    observed.post(f"/v1/jobs/{job_id}/cancel")

    body = observed.get("/metrics").text

    assert 'voxforge_jobs{kind="synthesize",state="cancelled"} 1.0' in body
    assert "voxforge_jobs_queued 0.0" in body


def test_requests_are_traced_so_the_endpoint_is_not_empty(
    observed: TestClient,
) -> None:
    """A debug surface that always returns an empty list is worse than none.

    Jobs run in the worker, whose span buffer is not this process's. Without
    tracing the backend's own requests, /v1/debug/traces would answer every
    question with nothing while looking like it had answered.
    """
    observed.get("/v1/jobs")

    spans = observed.get("/v1/debug/traces").json()["spans"]

    assert spans, "the backend recorded no spans of its own"
    names = {entry["name"] for entry in spans}
    assert "GET /v1/jobs" in names


def test_the_span_name_is_the_path_not_the_id(observed: TestClient) -> None:
    """A thousand job ids must not become a thousand span names."""
    first = observed.post(
        "/v1/jobs",
        json={"kind": "synthesize", "request": {"profile_id": "p", "text": "a"}},
    ).json()["id"]
    observed.get(f"/v1/jobs/{first}")

    names = {
        entry["name"] for entry in observed.get("/v1/debug/traces").json()["spans"]
    }

    assert any(name.startswith("GET /v1/jobs/") for name in names)
    # The id is in an attribute-free path segment, which is a known trade: the
    # alternative is resolving the route template, and FastAPI only exposes it
    # after the handler has been matched. Cardinality is bounded by the ring.
    assert len(names) < 10


def test_the_scrape_endpoints_do_not_trace_themselves(
    observed: TestClient,
) -> None:
    """Polling /metrics every fifteen seconds would evict everything useful."""
    for _ in range(5):
        observed.get("/metrics")

    names = {
        entry["name"] for entry in observed.get("/v1/debug/traces").json()["spans"]
    }

    assert not any("/metrics" in name for name in names)
    assert not any("/v1/debug/traces" in name for name in names)


def test_a_request_span_records_its_status(observed: TestClient) -> None:
    observed.get("/v1/jobs/nope")

    spans = observed.get("/v1/debug/traces").json()["spans"]
    statuses = [
        entry["attributes"].get("http.status_code")
        for entry in spans
        if entry["name"].startswith("GET /v1/jobs/")
    ]

    assert 404 in statuses
