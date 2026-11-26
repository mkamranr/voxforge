"""The separator engine, behind something the dub job can ask two questions.

:meth:`SeparationService.problem` is cheap and runs at stage 1: is the model
installed, and is the engine there at all? In the container runtime the engine
sits behind a compose profile that is off by default, so "not running" is the
usual answer, and it should arrive in the first second with the command that
fixes it -- not forty minutes in, at stage 3.

:meth:`SeparationService.separate` does the work.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import Method
from voxforge_core.engines.supervisor import (
    EngineCrashError,
    EngineProcess,
    EngineTimeoutError,
)
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager

__all__ = [
    "SEPARATION_CHANNELS",
    "SEPARATION_MODEL",
    "SEPARATION_SAMPLE_RATE_HZ",
    "SeparationService",
]

#: The model stage 3 uses. One today; the key is recorded in the stage's
#: address so a different model later would not reuse old stems.
SEPARATION_MODEL = "htdemucs"

#: What htdemucs was trained on, and so what stage 3 extracts for it.
SEPARATION_SAMPLE_RATE_HZ = 44_100
SEPARATION_CHANNELS = 2

#: ADR-020 measured RTF 1.39 on the slowest machine in the matrix. Five times
#: real time plus a margin for the model load leaves room for a slower one
#: without letting a wedged engine hold a job forever.
_RTF_ALLOWANCE = 5.0
_FIXED_ALLOWANCE_S = 600.0

_ENABLE_HINT = "Start it with: docker compose --profile separation up -d engine-demucs"


class SeparationService:
    """Runs the separator engine."""

    def __init__(
        self,
        *,
        models: ModelManager,
        manifest: EngineManifest,
        repo_root: Path,
        process_factory: Callable[[EngineManifest, Path], EngineProcess] | None = None,
    ) -> None:
        """Wire the collaborators. The engine process starts on first use."""
        self.models = models
        self.manifest = manifest
        self.repo_root = repo_root
        self._factory = process_factory or (
            lambda manifest, root: EngineProcess(manifest, repo_root=root)
        )
        self._process: EngineProcess | None = None

    def _engine(self) -> EngineProcess:
        if self._process is None:
            self._process = self._factory(self.manifest, self.repo_root)
        if not self._process.running:
            self._process.start()
        return self._process

    def problem(self) -> str | None:
        """Why separation cannot run here, or None if it can."""
        spec = find_model(self.manifest.id, SEPARATION_MODEL)
        if spec is None:  # pragma: no cover - a catalog bug
            return f"the catalog has no {SEPARATION_MODEL} model"
        if not self.models.is_installed(spec):
            return (
                f"the {SEPARATION_MODEL} separation model is not installed. Install "
                f"it with: voxforge models install {spec.engine_id} {spec.key}"
            )
        try:
            if self._engine().ping():
                return None
        except (EngineCrashError, EngineTimeoutError, OSError) as error:
            return f"the separation engine is not running ({error}). {_ENABLE_HINT}"
        return f"the separation engine did not answer. {_ENABLE_HINT}"

    def separate(
        self, audio: Path, vocals: Path, bed: Path, *, duration_s: float
    ) -> None:
        """Write ``audio``'s vocals stem to ``vocals`` and the rest to ``bed``."""
        spec = find_model(self.manifest.id, SEPARATION_MODEL)
        if spec is None:  # pragma: no cover - a catalog bug
            raise LookupError(f"the catalog has no {SEPARATION_MODEL} model")
        installed = self.models.require(spec)

        engine = self._engine()
        loaded = engine.call(Method.LOAD, {"model_dir": str(installed.directory)})
        if loaded.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not load {spec.key}: "
                f"{loaded.error_code}: {loaded.error_message}"
            )
        response = engine.call(
            Method.SEPARATE,
            {
                "audio_path": str(audio),
                "vocals_path": str(vocals),
                "bed_path": str(bed),
            },
            timeout=_FIXED_ALLOWANCE_S + _RTF_ALLOWANCE * max(duration_s, 0.0),
        )
        if response.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not separate: "
                f"{response.error_code}: {response.error_message}"
            )

    def close(self) -> None:
        """Stop the engine, if one was started."""
        if self._process is not None:
            self._process.stop()
            self._process = None
