"""The container runtime's transport, in the cases only it has.

The shared lifecycle and failure contract runs over both transports in
``test_engine_supervisor.py``. What is here is specific to reaching an engine
through its gateway: runtime selection, endpoint parsing, an unreachable or
undeclared gateway, and a real synthesis whose audio crosses the side channel
while its control messages cross the socket.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio import read_wav
from voxforge_core.config import Settings
from voxforge_core.engines.manifest import (
    Capabilities,
    EngineManifest,
    ManifestError,
    engine_runtime,
    load_manifest,
)
from voxforge_core.engines.remote import RemoteProcess, parse_endpoint
from voxforge_core.engines.supervisor import EngineCrashError, EngineProcess
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisRequest, SynthesisService

FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _manifest(**overrides: object) -> EngineManifest:
    base = EngineManifest(
        id="fake",
        kind="tts",
        languages=("en",),
        supports=Capabilities(),
        devices=("cpu",),
        platforms=("linux-x86_64",),
        license="MIT",
        interpreter=sys.executable,
        worker_module="worker",
        source_dir=FAKE_DIR,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class TestRuntimeSelection:
    def test_unset_means_host(self) -> None:
        assert engine_runtime({}) == "host"

    @pytest.mark.parametrize("value", ["container", "CONTAINER", " container "])
    def test_container_is_recognised(self, value: str) -> None:
        assert engine_runtime({"VOXFORGE_RUNTIME": value}) == "container"

    def test_an_unknown_value_is_an_error_not_a_fallback(self) -> None:
        """Falling back to host inside a container would blame a missing venv."""
        with pytest.raises(ManifestError, match="VOXFORGE_RUNTIME"):
            engine_runtime({"VOXFORGE_RUNTIME": "kubernetes"})

    def test_the_supervisor_reads_the_environment_by_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VOXFORGE_RUNTIME", "container")
        assert EngineProcess(_manifest(), repo_root=FAKE_DIR).runtime == "container"

    def test_an_explicit_runtime_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VOXFORGE_RUNTIME", "container")
        engine = EngineProcess(_manifest(), repo_root=FAKE_DIR, runtime="host")
        assert engine.runtime == "host"


class TestEndpoints:
    def test_parses_host_and_port(self) -> None:
        assert parse_endpoint("engine-piper:7700") == ("engine-piper", 7700)

    @pytest.mark.parametrize(
        "bad",
        ["engine-piper", ":7700", "engine-piper:", "engine:x", "engine:0", "e:70000"],
    )
    def test_rejects_malformed_endpoints(self, bad: str) -> None:
        with pytest.raises(ValueError, match="endpoint"):
            parse_endpoint(bad)

    @pytest.mark.parametrize("engine", ["piper", "whisper"])
    def test_every_shipped_manifest_declares_an_endpoint(self, engine: str) -> None:
        """Without one an engine cannot run in the only deployed runtime."""
        manifest = load_manifest(
            REPO_ROOT / "services" / "engines" / engine / "manifest.yaml"
        )
        host, port = parse_endpoint(manifest.endpoint)
        assert host == f"engine-{engine}"
        assert port == 7700


class TestUnreachable:
    def test_a_missing_endpoint_says_how_to_fix_it(self) -> None:
        engine = EngineProcess(_manifest(), repo_root=FAKE_DIR, runtime="container")
        with pytest.raises(EngineCrashError, match="endpoint"):
            engine.start()

    def test_a_gateway_that_is_not_there_names_the_container_check(self) -> None:
        manifest = _manifest(endpoint=f"127.0.0.1:{_free_port()}")
        engine = EngineProcess(
            manifest, repo_root=FAKE_DIR, runtime="container", connect_timeout=2.0
        )
        with pytest.raises(EngineCrashError, match="docker compose ps"):
            engine.start()

    def test_ping_is_false_rather_than_raising_when_unreachable(self) -> None:
        manifest = _manifest(endpoint=f"127.0.0.1:{_free_port()}")
        engine = EngineProcess(
            manifest, repo_root=FAKE_DIR, runtime="container", connect_timeout=1.0
        )
        # ping is the health check; a health check that throws is not one.
        assert engine.ping() is False


class TestRemoteProcess:
    def test_poll_is_none_while_connected_and_set_after(
        self, engine_gateway: Callable[[str], str]
    ) -> None:
        process = RemoteProcess(engine_gateway("worker"))
        assert process.poll() is None
        process.stdin.write('{"id":1,"method":"shutdown","params":{}}\n')
        assert process.wait(timeout=10) == 0
        assert process.poll() == 0
        process.close()

    def test_a_lost_connection_reports_an_unknown_exit(
        self, engine_gateway: Callable[[str], str]
    ) -> None:
        process = RemoteProcess(engine_gateway("worker"))
        process.kill()
        # Either the gateway's exit line arrived (killed: non-zero) or the
        # connection simply ended (-1). Never 0, and never a hang.
        assert process.wait(timeout=10) != 0


class TestSynthesisOverTheGateway:
    def test_audio_crosses_the_side_channel_and_control_the_socket(
        self,
        settings: Settings,
        db: DbEngine,
        models: ModelManager,
        manifest: EngineManifest,
        profile: str,
        engine_gateway: Callable[[str], str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The container runtime end to end, minus the containers.

        The engine writes the WAV to the path the supervisor names, which in
        compose is the shared ``/data`` volume. Here both sides share a
        temporary directory, which is the same contract.
        """
        monkeypatch.setenv("VOXFORGE_RUNTIME", "container")
        remote = replace(manifest, endpoint=engine_gateway("tts_worker"))
        service = SynthesisService(
            settings=settings, db=db, models=models, manifest=remote, repo_root=FAKE_DIR
        )
        try:
            take = service.synthesize(
                SynthesisRequest(profile_id=profile, text="Hello.")
            )
        finally:
            service.close()
        assert take.audio_path.is_file()
        assert read_wav(take.audio_path).frames > 0


class TestSideChannelLocation:
    def test_synthesis_hands_the_engine_a_path_on_the_data_volume(
        self, service: SynthesisService, profile: str, settings: Settings
    ) -> None:
        """A path under /tmp would exist only in the backend's container."""
        seen: list[str] = []
        engine = service._engine()
        original = engine.call

        def spy(
            method: str, params: dict[str, object] | None = None, **kw: object
        ) -> object:
            if params and "output_path" in params:
                seen.append(str(params["output_path"]))
            return original(method, params, **kw)  # type: ignore[arg-type]

        engine.call = spy  # type: ignore[method-assign]
        service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))
        assert seen
        assert all(Path(path).is_relative_to(settings.scratch_dir) for path in seen)
