"""Job submission, listing, cancellation, and the event stream.

The stream is the part worth testing carefully. Its whole value is that a
client which loses its connection -- or a backend that restarts -- resumes from
exactly where it left off, and the failure mode of getting that wrong is
subtle: duplicated events look like a stutter, skipped ones look like the job
did less than it did.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from voxforge_core.jobs.state import JobState

SYNTH = {"kind": "synthesize", "request": {"profile_id": "p1", "text": "Hello."}}


def submit(client: TestClient, payload: dict[str, object] | None = None) -> str:
    response = client.post("/v1/jobs", json=payload or SYNTH)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


# -- submission ---------------------------------------------------------------


def test_a_submitted_job_is_queued_with_its_stages(client: TestClient) -> None:
    """The whole plan is visible from submission: "step 2 of 3" needs the 3."""
    response = client.post("/v1/jobs", json=SYNTH)

    assert response.status_code == 201
    body = response.json()
    assert body["state"] == JobState.QUEUED.value
    assert [stage["name"] for stage in body["stages"]] == [
        "plan",
        "render",
        "assemble",
    ]
    assert body["progress"] == 0.0


def test_transcription_has_its_own_stages(client: TestClient) -> None:
    response = client.post(
        "/v1/jobs", json={"kind": "transcribe", "request": {"audio_path": "/a.wav"}}
    )

    assert response.status_code == 201
    assert [stage["name"] for stage in response.json()["stages"]] == [
        "probe",
        "transcribe",
        "cleanup",
    ]


def test_an_unknown_kind_is_refused_with_the_known_ones(client: TestClient) -> None:
    """A 422 naming the alternatives, not a job that can never run."""
    response = client.post("/v1/jobs", json={"kind": "translate", "request": {}})

    assert response.status_code == 422
    assert "synthesize" in response.text
    assert "transcribe" in response.text


# -- reading ------------------------------------------------------------------


def test_listing_omits_stages_and_fetching_one_includes_them(
    client: TestClient,
) -> None:
    job_id = submit(client)

    listed = client.get("/v1/jobs").json()
    assert listed[0]["stages"] == []

    one = client.get(f"/v1/jobs/{job_id}").json()
    assert len(one["stages"]) == 3


def test_listing_can_filter_by_state(client: TestClient) -> None:
    submit(client)

    assert len(client.get("/v1/jobs", params={"state": "queued"}).json()) == 1
    assert client.get("/v1/jobs", params={"state": "succeeded"}).json() == []


def test_an_unknown_state_filter_is_refused(client: TestClient) -> None:
    response = client.get("/v1/jobs", params={"state": "hopeful"})

    assert response.status_code == 422
    assert "queued" in response.text


def test_an_unknown_job_is_a_404(client: TestClient) -> None:
    assert client.get("/v1/jobs/nope").status_code == 404
    assert client.post("/v1/jobs/nope/cancel").status_code == 404
    assert client.get("/v1/jobs/nope/events").status_code == 404
    assert client.get("/v1/jobs/nope/stream").status_code == 404


# -- cancellation -------------------------------------------------------------


def test_cancelling_a_queued_job_is_immediate(client: TestClient) -> None:
    """Nothing has started, so there is nothing to ask."""
    job_id = submit(client)

    response = client.post(f"/v1/jobs/{job_id}/cancel")

    assert response.status_code == 200
    assert response.json()["state"] == JobState.CANCELLED.value


def test_cancelling_twice_is_not_an_error(client: TestClient) -> None:
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    assert client.post(f"/v1/jobs/{job_id}/cancel").status_code == 200


# -- the event log ------------------------------------------------------------


def test_after_seq_is_exclusive_and_defaults_to_everything(
    client: TestClient,
) -> None:
    """The off-by-one the whole replay mechanism turns on.

    Sequence numbers start at zero, so "I have seen nothing" cannot be
    expressed as zero -- it is -1. A client that has seen event 0 sends 0 and
    must not receive it again.
    """
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    everything = client.get(f"/v1/jobs/{job_id}/events").json()
    assert [event["seq"] for event in everything] == [0, 1]

    after_zero = client.get(f"/v1/jobs/{job_id}/events", params={"after_seq": 0}).json()
    assert [event["seq"] for event in after_zero] == [1]

    assert client.get(f"/v1/jobs/{job_id}/events", params={"after_seq": 1}).json() == []


def test_events_are_per_job(client: TestClient) -> None:
    """A client watching one job must not see gaps where another's fell."""
    first, second = submit(client), submit(client)

    for job_id in (first, second):
        assert [
            event["seq"] for event in client.get(f"/v1/jobs/{job_id}/events").json()
        ] == [0]


# -- the stream ---------------------------------------------------------------


def parse_sse(body: str) -> list[dict[str, str]]:
    """Split a stream into its frames. Comment lines are keep-alives."""
    frames = []
    for block in body.split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue
        fields: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(": ")
            fields[key] = value
        frames.append(fields)
    return frames


def test_the_stream_replays_a_finished_job_and_closes(client: TestClient) -> None:
    """A client watching a job that already ended gets the history and an end.

    Not an open connection that never says anything, which is what a naive
    "only send new events" implementation does.
    """
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    response = client.get(f"/v1/jobs/{job_id}/stream")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = parse_sse(response.text)
    assert [json.loads(frame["data"])["type"] for frame in frames] == [
        "job.created",
        "job.cancelled",
    ]


def test_frames_carry_no_event_name(client: TestClient) -> None:
    """A named SSE event only reaches a listener registered for that name.

    EventSource.onmessage would receive nothing, and a client registering
    names would silently miss every type added after it was written. The type
    travels in the JSON instead.
    """
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    frames = parse_sse(client.get(f"/v1/jobs/{job_id}/stream").text)

    assert all("event" not in frame for frame in frames)
    assert all("type" in json.loads(frame["data"]) for frame in frames)


def test_the_event_id_is_the_durable_sequence_number(client: TestClient) -> None:
    """Not a counter local to the connection.

    This is what makes browser auto-reconnection work: EventSource sends the
    last id back as Last-Event-ID. A per-connection counter would resume from
    the wrong place, which is worse than not resuming, because it looks like
    it worked.
    """
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    frames = parse_sse(client.get(f"/v1/jobs/{job_id}/stream").text)

    assert [frame["id"] for frame in frames] == ["0", "1"]


def test_the_stream_resumes_from_last_event_id(client: TestClient) -> None:
    """The header a reconnecting EventSource sends without being asked."""
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    response = client.get(f"/v1/jobs/{job_id}/stream", headers={"Last-Event-ID": "0"})

    frames = parse_sse(response.text)
    assert [frame["id"] for frame in frames] == ["1"]


def test_an_explicit_after_seq_beats_the_header(client: TestClient) -> None:
    """A client that knows better than its EventSource should be able to say so."""
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    response = client.get(
        f"/v1/jobs/{job_id}/stream",
        params={"after_seq": -1},
        headers={"Last-Event-ID": "0"},
    )

    assert len(parse_sse(response.text)) == 2


def test_a_malformed_last_event_id_replays_everything(client: TestClient) -> None:
    """Better than refusing to reconnect a client over a bad header."""
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    response = client.get(
        f"/v1/jobs/{job_id}/stream", headers={"Last-Event-ID": "banana"}
    )

    assert len(parse_sse(response.text)) == 2


def test_the_stream_is_not_buffered_by_proxies(client: TestClient) -> None:
    """Nginx buffers streamed responses by default.

    That turns per-sentence progress into one burst at the end, which defeats
    the entire point of streaming it.
    """
    job_id = submit(client)
    client.post(f"/v1/jobs/{job_id}/cancel")

    response = client.get(f"/v1/jobs/{job_id}/stream")

    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["cache-control"] == "no-store"
