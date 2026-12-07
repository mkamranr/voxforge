"""The diarizer engine, behind the same two questions as the separator.

:meth:`DiarizationService.problem` is cheap and runs at stage 1, so a missing
model or a stopped engine is reported in the first second, with the fix.
Unlike separation, diarization is on by default (ADR-025): the engine is in
the default compose stack, so "not running" is unusual, and the hint says how
to dub without it as well as how to start it.

:meth:`DiarizationService.diarize` does the work and returns raw turns, with
cluster numbers. Naming speakers and joining them to words is
:mod:`voxforge_core.dubbing.speakers`'s job, not this one's.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from voxforge_core.dubbing.speakers import Turn, turns_from_payload
from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import Method
from voxforge_core.engines.supervisor import (
    EngineCrashError,
    EngineProcess,
    EngineTimeoutError,
)
from voxforge_core.models.catalog import ModelSpec, find_model
from voxforge_core.models.manager import ModelManager

__all__ = ["DIARIZATION_MODEL", "DiarizationService", "Settings"]

#: The catalog key of the model pair (segmentation and embedding). Recorded in
#: the stage's address so a different pair later would not reuse old turns.
DIARIZATION_MODEL = "pyannote-seg3-campplus"

#: Generous next to the measured RTF (benchmarks.md), so a slower machine is
#: not mistaken for a wedged engine, but bounded so a wedged one is caught.
_RTF_ALLOWANCE = 1.0
_FIXED_ALLOWANCE_S = 120.0

_HINT = (
    "Start it with: docker compose up -d engine-diarize. "
    "Or dub as one speaker, which does not need it."
)


class Settings:
    """The tuning ADR-025 chose. Part of the stage's address."""

    #: The segmentation window's step, as a fraction of its 10 s length.
    #: sherpa-onnx's default, 0.1, measured RTF 0.27 on dev-win: over the
    #: budget. 0.25 measured 0.04 (benchmarks.md).
    WINDOW_SHIFT = 0.25
    #: Clustering distance under which two local speakers are one person.
    #: Tuned on 12 VoxConverse dev recordings, best of 0.3 to 0.9 for both
    #: CAM++ models; held-out figures are in benchmarks.md.
    THRESHOLD = 0.7


class DiarizationService:
    """Runs the diarizer engine."""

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

    def _spec(self) -> ModelSpec:
        spec = find_model(self.manifest.id, DIARIZATION_MODEL)
        if spec is None:  # pragma: no cover - a catalog bug
            raise LookupError(f"the catalog has no {DIARIZATION_MODEL} model")
        return spec

    def problem(self) -> str | None:
        """Why diarization cannot run here, or None if it can."""
        spec = self._spec()
        if not self.models.is_installed(spec):
            return (
                "the speaker detection models are not installed. Install them "
                f"with: voxforge models install {spec.engine_id} {spec.key}"
            )
        try:
            if self._engine().ping():
                return None
        except (EngineCrashError, EngineTimeoutError, OSError) as error:
            return f"the speaker detection engine is not running ({error}). {_HINT}"
        return f"the speaker detection engine did not answer. {_HINT}"

    def diarize(
        self, audio: Path, *, duration_s: float, speakers: int | None
    ) -> list[Turn]:
        """Who spoke when in ``audio``, a 16 kHz mono WAV.

        ``speakers`` is the exact count when the user gave one, otherwise the
        count comes from :attr:`Settings.THRESHOLD`.
        """
        spec = self._spec()
        installed = self.models.require(spec)
        segmentation, embedding = (installed.directory / f.filename for f in spec.files)

        engine = self._engine()
        loaded = engine.call(
            Method.LOAD,
            {
                "segmentation": str(segmentation),
                "embedding": str(embedding),
                "window_shift": Settings.WINDOW_SHIFT,
            },
        )
        if loaded.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not load {spec.key}: "
                f"{loaded.error_code}: {loaded.error_message}"
            )
        response = engine.call(
            Method.DIARIZE,
            {
                "audio_path": str(audio),
                "speakers": speakers or 0,
                "threshold": Settings.THRESHOLD,
            },
            timeout=_FIXED_ALLOWANCE_S + _RTF_ALLOWANCE * max(duration_s, 0.0),
        )
        if response.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not diarize: "
                f"{response.error_code}: {response.error_message}"
            )
        return turns_from_payload(response.result.get("turns", []))

    def close(self) -> None:
        """Stop the engine, if one was started."""
        if self._process is not None:
            self._process.stop()
            self._process = None
