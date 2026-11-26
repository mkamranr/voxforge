"""The separator engine's client: the stage-1 question, and the work call."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from voxforge_core.engines.manifest import Capabilities, EngineManifest
from voxforge_core.engines.protocol import Method, Response
from voxforge_core.engines.supervisor import EngineCrashError
from voxforge_core.models.catalog import ModelSpec
from voxforge_core.models.manager import InstalledModel
from voxforge_core.separation.service import SeparationService

MANIFEST = EngineManifest(
    id="demucs",
    kind="separator",
    languages=("model-dependent",),
    supports=Capabilities(),
    devices=("cpu",),
    platforms=("linux-x86_64",),
    license="MIT",
)


@dataclass
class FakeModels:
    installed: bool = True

    def is_installed(self, _spec: ModelSpec) -> bool:
        return self.installed

    def require(self, spec: ModelSpec) -> InstalledModel:
        directory = Path("/data/models/installed/demucs/htdemucs")
        return InstalledModel(
            spec.engine_id, spec.key, directory, directory / "x.th", 0, spec.license
        )


@dataclass
class FakeProcess:
    running: bool = False
    refuse_to_start: bool = False
    answers_ping: bool = True
    fail: str = ""
    calls: list[tuple[str, dict[str, Any], float | None]] = field(default_factory=list)

    def start(self) -> None:
        if self.refuse_to_start:
            raise EngineCrashError("demucs", "connection refused", None)
        self.running = True

    def stop(self) -> None:
        self.running = False

    def ping(self, *, timeout: float = 10.0) -> bool:
        return self.answers_ping

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Response:
        self.calls.append((method, params or {}, timeout))
        if method == self.fail:
            return Response(
                id=1, ok=False, error_code="engine_error", error_message="x"
            )
        return Response(id=1, ok=True, result={})


def _service(process: FakeProcess, *, installed: bool = True) -> SeparationService:
    return SeparationService(
        models=FakeModels(installed),  # type: ignore[arg-type]
        manifest=MANIFEST,
        repo_root=Path(),
        process_factory=lambda _m, _r: process,  # type: ignore[arg-type,return-value]
    )


class TestProblem:
    def test_none_when_installed_and_answering(self) -> None:
        assert _service(FakeProcess()).problem() is None

    def test_an_uninstalled_model_names_the_install_command(self) -> None:
        reason = _service(FakeProcess(), installed=False).problem()
        assert reason is not None
        assert "voxforge models install demucs htdemucs" in reason

    def test_an_absent_engine_names_the_compose_profile(self) -> None:
        reason = _service(FakeProcess(refuse_to_start=True)).problem()
        assert reason is not None
        assert "--profile separation" in reason

    def test_an_engine_that_does_not_answer_is_a_problem(self) -> None:
        reason = _service(FakeProcess(answers_ping=False)).problem()
        assert reason is not None
        assert "did not answer" in reason


class TestSeparate:
    def test_loads_then_separates_with_a_timeout_scaled_to_duration(self) -> None:
        process = FakeProcess()

        _service(process).separate(
            Path("/m.wav"), Path("/v.wav"), Path("/b.wav"), duration_s=600.0
        )

        assert [c[0] for c in process.calls] == [Method.LOAD, Method.SEPARATE]
        _method, params, timeout = process.calls[1]
        assert params == {
            "audio_path": str(Path("/m.wav")),
            "vocals_path": str(Path("/v.wav")),
            "bed_path": str(Path("/b.wav")),
        }
        assert timeout is not None and timeout > 600.0 * 1.39

    @pytest.mark.parametrize("method", [Method.LOAD, Method.SEPARATE])
    def test_an_engine_failure_names_the_engine(self, method: str) -> None:
        with pytest.raises(RuntimeError, match="demucs could not"):
            _service(FakeProcess(fail=method)).separate(
                Path("/m.wav"), Path("/v.wav"), Path("/b.wav"), duration_s=1.0
            )
