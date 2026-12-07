"""Discovering engines and building the services that use them.

Extracted from the API's ``build_resources`` when the M4 worker needed the same
thing. Both processes have to agree on which engine runs here and which model
directory it reads, and two copies of "pick the first TTS manifest that runs on
this platform" is two answers waiting to differ -- the symptom being a job that
renders with one voice while the UI shows another.

The API keeps its own resources object on top of this: it also holds cleanup
settings and dictation state, which the worker has no use for.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine as DbEngine

from voxforge_core.asr.transcription import TranscriptionService
from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.diarization.service import DiarizationService
from voxforge_core.engines.manifest import EngineManifest, ManifestError
from voxforge_core.engines.registry import EngineRegistry
from voxforge_core.models.manager import ModelManager
from voxforge_core.separation.service import SeparationService
from voxforge_core.synthesis import SynthesisService
from voxforge_core.translation.engine import EngineTranslator

__all__ = [
    "EngineServices",
    "build_engine_services",
    "engines_root",
    "find_repo_root",
]

logger = logging.getLogger("voxforge.runtime")


def find_repo_root() -> Path:
    """Walk up to the repository root, for locating engine directories.

    Locates engine sources for the host runtime. The container runtime sets
    ``Settings.engines_dir`` instead, because the api image carries the
    manifests rather than the repository (ADR-018).
    """
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pnpm-workspace.yaml").is_file():
            return parent
    return Path.cwd()


def engines_root(settings: Settings, repo_root: Path) -> Path:
    """Where engine manifests are discovered: the setting, else the repository."""
    if settings.engines_dir is not None:
        return settings.engines_dir
    return repo_root / "services" / "engines"


def _first_runnable(registry: EngineRegistry, kind: str) -> EngineManifest | None:
    """The first engine of a kind that can run on this platform.

    ``runs_here`` is the filter that matters: a manifest can be present and
    still be for another operating system, and starting it would fail with a
    missing interpreter rather than with "not available here".
    """
    return next(
        (
            manifest
            for manifest in registry.all()
            if manifest.kind == kind and manifest.runs_here()
        ),
        None,
    )


@dataclass
class EngineServices:
    """The engine-backed collaborators, and what they were built from."""

    settings: Settings
    db: DbEngine
    models: ModelManager
    registry: EngineRegistry
    repo_root: Path
    #: None when no engine of that kind is available here. Callers report that
    #: as a clear "nothing installed" rather than failing obscurely later.
    synthesis: SynthesisService | None = None
    transcription: TranscriptionService | None = None
    translation: EngineTranslator | None = None
    separation: SeparationService | None = None
    diarization: DiarizationService | None = None

    def close(self) -> None:
        """Stop any engine subprocess these services started.

        The worker calls this on the way out. Without it the engine is left to
        the parent-death pipe, which works but means the engine is killed
        rather than asked -- and an engine that is killed has no chance to
        release whatever it was holding.
        """
        for service in (
            self.synthesis,
            self.transcription,
            self.translation,
            self.separation,
            self.diarization,
        ):
            if service is not None:
                service.close()


def build_engine_services(
    settings: Settings, *, db: DbEngine | None = None
) -> EngineServices:
    """Discover engines and build the services for the ones that run here.

    ``db`` is injectable so a caller that already has an engine does not open a
    second connection pool to the same file -- which SQLite tolerates but which
    doubles the number of writers contending for its lock.
    """
    settings.ensure_data_dirs()

    if db is None:
        db = create_database_engine(settings.database_path)
        # Alembic owns the schema in a real installation; create_all covers a
        # database that has never had migrations run, so a first launch works
        # rather than failing on a missing table.
        Base.metadata.create_all(db)

    repo_root = find_repo_root()
    registry = EngineRegistry()
    try:
        registry.discover(engines_root(settings, repo_root))
    except (ManifestError, OSError) as error:
        # A broken manifest must not prevent startup: the user still needs the
        # settings screens that would let them fix it.
        logger.warning("engine discovery failed: %s", error)

    models = ModelManager(settings.models_dir, db)
    services = EngineServices(
        settings=settings,
        db=db,
        models=models,
        registry=registry,
        repo_root=repo_root,
    )

    tts = _first_runnable(registry, "tts")
    if tts is None:
        logger.warning("no TTS engine is available on this platform")
    else:
        services.synthesis = SynthesisService(
            settings=settings,
            db=db,
            models=models,
            manifest=tts,
            repo_root=repo_root,
        )

    asr = _first_runnable(registry, "asr")
    if asr is None:
        logger.warning("no ASR engine is available on this platform")
    else:
        services.transcription = TranscriptionService(
            settings=settings,
            db=db,
            models=models,
            manifest=asr,
            repo_root=repo_root,
        )

    mt = _first_runnable(registry, "mt")
    if mt is None:
        logger.warning("no translation engine is available on this platform")
    else:
        services.translation = EngineTranslator(
            models=models, manifest=mt, repo_root=repo_root
        )

    separator = _first_runnable(registry, "separator")
    if separator is None:
        # Expected: separation is Linux-only and opt-in (ADR-020).
        logger.info("no separation engine is available on this platform")
    else:
        services.separation = SeparationService(
            models=models, manifest=separator, repo_root=repo_root
        )

    diarizer = _first_runnable(registry, "diarizer")
    if diarizer is None:
        # Unexpected, unlike separation: the engine runs on every platform and
        # is in the default stack (ADR-025). Dubs can still run as one speaker.
        logger.warning("no diarization engine is available on this platform")
    else:
        services.diarization = DiarizationService(
            models=models, manifest=diarizer, repo_root=repo_root
        )

    return services
