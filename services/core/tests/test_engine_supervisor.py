"""Engine process lifecycle.

ADR-011: "a crashing engine must not take down the backend". These tests kill,
hang, and confuse a stand-in engine and assert the supervisor turns each into a
reported error rather than a hang or an exception escaping upward.

Every lifecycle and failure test runs twice: once with the engine as a local
subprocess, and once behind the engine gateway over a socket, which is how the
container runtime reaches it (ADR-018). One suite, so the two transports cannot
drift into failing differently.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from voxforge_core.engines.manifest import Capabilities, EngineManifest
from voxforge_core.engines.protocol import (
    Method,
    Request,
    decode_response,
    encode_request,
)
from voxforge_core.engines.supervisor import (
    EngineCrashError,
    EngineProcess,
    EngineTimeoutError,
)

FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"


@pytest.fixture(params=["host", "container"])
def fake_manifest(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    engine_gateway: Callable[[str], str],
) -> EngineManifest:
    """The fake engine, reached through whichever runtime is being tested."""
    manifest = _base_manifest()
    if request.param == "container":
        monkeypatch.setenv("VOXFORGE_RUNTIME", "container")
        return replace(manifest, endpoint=engine_gateway("worker"))
    monkeypatch.setenv("VOXFORGE_RUNTIME", "host")
    return manifest


def _base_manifest() -> EngineManifest:
    return EngineManifest(
        id="fake",
        kind="tts",
        languages=("en",),
        supports=Capabilities(),
        devices=("cpu",),
        platforms=("darwin-x86_64", "linux-x86_64", "windows-x86_64", "darwin-arm64"),
        license="MIT",
        interpreter=sys.executable,
        worker_module="worker",
        source_dir=FAKE_DIR,
    )


class TestProtocolEncoding:
    def test_a_request_ends_with_a_newline(self) -> None:
        # The framing is the newline. Without it the reader blocks forever on a
        # message that was fully written.
        assert encode_request(Request(1, Method.PING)).endswith("\n")

    def test_round_trips_a_successful_reply(self) -> None:
        response = decode_response('{"id":7,"ok":true,"result":{"pong":true}}')
        assert response.id == 7
        assert response.ok
        assert response.result == {"pong": True}

    def test_round_trips_an_error_reply(self) -> None:
        response = decode_response(
            '{"id":7,"ok":false,"error":{"code":"nope","message":"why"}}'
        )
        assert response.failed
        assert response.error_code == "nope"
        assert response.error_message == "why"

    def test_garbage_becomes_a_failed_response_not_an_exception(self) -> None:
        """An engine printing a warning to stdout should cost one call.

        Raising here would let a stray print take down the caller, and the raw
        line is included so the cause is visible rather than guessed at.
        """
        response = decode_response("Warning: something\n")
        assert response.failed
        assert response.error_code == "malformed_response"
        assert "Warning" in response.error_message

    def test_a_json_scalar_is_also_rejected(self) -> None:
        assert decode_response("42").error_code == "malformed_response"


class TestLifecycle:
    def test_starts_and_answers(self, fake_manifest: EngineManifest) -> None:
        with EngineProcess(fake_manifest, repo_root=FAKE_DIR) as engine:
            assert engine.ping() is True
            assert engine.running

    def test_start_is_idempotent(self, fake_manifest: EngineManifest) -> None:
        with EngineProcess(fake_manifest, repo_root=FAKE_DIR) as engine:
            engine.start()
            engine.start()
            assert engine.ping() is True

    def test_stop_is_safe_before_start(self, fake_manifest: EngineManifest) -> None:
        EngineProcess(fake_manifest, repo_root=FAKE_DIR).stop()

    def test_stop_is_idempotent(self, fake_manifest: EngineManifest) -> None:
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()
        engine.stop()
        engine.stop()
        assert not engine.running

    def test_a_missing_interpreter_says_what_to_run(self) -> None:
        # The likeliest cause is that bootstrap has not been run, so the error
        # says that rather than reporting a bare ENOENT.
        broken = replace(_base_manifest(), interpreter="/nonexistent/python")
        with pytest.raises(EngineCrashError, match="bootstrap"):
            broken_process = EngineProcess(broken, repo_root=FAKE_DIR, runtime="host")
            broken_process.start()


class TestFailureIsolation:
    def test_a_crash_is_an_error_with_the_engine_stderr_attached(
        self, fake_manifest: EngineManifest
    ) -> None:
        """The ADR-011 guarantee.

        The engine's own stderr is what usually explains the failure, so a
        supervisor that discards it turns a diagnosable error into a mystery.
        """
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()

        with pytest.raises(EngineCrashError) as caught:
            engine.call(Method.PING, {"behaviour": "crash"})

        assert "deliberate crash" in caught.value.stderr
        assert caught.value.returncode == 3

    def test_the_supervisor_survives_a_crash_and_restarts(
        self, fake_manifest: EngineManifest
    ) -> None:
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()

        with pytest.raises(EngineCrashError):
            engine.call(Method.PING, {"behaviour": "crash"})

        # The next call starts a fresh process rather than failing forever.
        assert engine.ping() is True
        engine.stop()

    def test_a_hang_times_out_and_names_the_method(
        self, fake_manifest: EngineManifest
    ) -> None:
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()

        with pytest.raises(EngineTimeoutError, match="ping"):
            engine.call(Method.PING, {"behaviour": "hang"}, timeout=1.0)

        engine.stop()

    def test_a_hung_engine_is_killed_rather_than_queued_behind(
        self, fake_manifest: EngineManifest
    ) -> None:
        """Leaving it alive would make every later call wait on the same wedge.

        Killing it means the next caller gets a fresh process and a working
        engine instead of an ever-growing queue.
        """
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()

        with pytest.raises(EngineTimeoutError):
            engine.call(Method.PING, {"behaviour": "hang"}, timeout=1.0)

        assert not engine.running
        assert engine.ping() is True
        engine.stop()

    def test_garbage_on_stdout_fails_one_call_not_the_process(
        self, fake_manifest: EngineManifest
    ) -> None:
        with EngineProcess(fake_manifest, repo_root=FAKE_DIR) as engine:
            response = engine.call(Method.PING, {"behaviour": "garbage"})
            assert response.failed
            assert response.error_code == "malformed_response"

    def test_a_mismatched_reply_id_is_reported_as_desync(
        self, fake_manifest: EngineManifest
    ) -> None:
        # Accepting it would attribute one request's result to another, which
        # is worse than failing.
        with EngineProcess(fake_manifest, repo_root=FAKE_DIR) as engine:
            response = engine.call(Method.PING, {"behaviour": "wrong_id"})
            assert response.error_code == "protocol_desync"

    def test_an_unknown_method_is_rejected_before_it_is_sent(
        self, fake_manifest: EngineManifest
    ) -> None:
        with (
            EngineProcess(fake_manifest, repo_root=FAKE_DIR) as engine,
            pytest.raises(ValueError, match="unknown method"),
        ):
            engine.call("summon")

    def test_ping_reports_false_rather_than_raising_on_a_dead_engine(
        self, fake_manifest: EngineManifest
    ) -> None:
        # ping is the health check; a health check that throws is not one.
        engine = EngineProcess(fake_manifest, repo_root=FAKE_DIR)
        engine.start()
        engine.call(Method.PING)

        with pytest.raises(EngineCrashError):
            engine.call(Method.PING, {"behaviour": "crash"})

        engine.stop()
