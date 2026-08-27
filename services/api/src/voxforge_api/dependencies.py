"""Shared request-scoped resources.

Everything expensive -- the database engine, the model manager, the engine
subprocess -- is built once during startup and hung on ``app.state``. Building
them per request would spawn an engine process per call, which is the sort of
thing that works fine in development and falls over the first time two requests
arrive together.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import Engine as DbEngine

from voxforge_api.schemas.transcription import CleanupConfigRead, CleanupConfigWrite
from voxforge_core.asr.transcription import TranscriptionService
from voxforge_core.cleanup.endpoint import classify_endpoint, describe_tier
from voxforge_core.cleanup.rules import CleanupRules
from voxforge_core.cleanup.settings import (
    CleanupSettings,
    CredentialStore,
    load_settings,
    save_settings,
)
from voxforge_core.config import Settings
from voxforge_core.engines.registry import EngineRegistry
from voxforge_core.jobs.store import JobStore
from voxforge_core.jobs.supervisor import WorkerProcess
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisService

__all__ = [
    "AppResources",
    "ResourcesDep",
    "SettingsDep",
    "get_resources",
]


@dataclass(slots=True)
class AppResources:
    """Long-lived collaborators, created at startup."""

    settings: Settings
    db: DbEngine
    models: ModelManager
    registry: EngineRegistry
    repo_root: Path
    #: None until an engine is available. Synthesis routes report a clear
    #: 503 rather than failing obscurely when no engine is installed.
    synthesis: SynthesisService | None = None
    #: Likewise for speech recognition.
    transcription: TranscriptionService | None = None
    #: The durable job queue (M4). Always present -- unlike the engine-backed
    #: services, it needs nothing installed to work.
    jobs: JobStore | None = None
    #: The worker process, when this backend started one. None when a worker
    #: was started separately, which is the normal case in development.
    worker: WorkerProcess | None = None

    def require_jobs(self) -> JobStore:
        """The job store.

        A 500 rather than a 503: unlike the engine-backed services, its absence
        is a wiring bug rather than something the user can install their way
        out of.
        """
        if self.jobs is None:  # pragma: no cover - wiring bug
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="the job store was not initialised",
            )
        return self.jobs

    def require_synthesis(self) -> SynthesisService:
        """The synthesis service, or a 503 explaining what is missing."""
        if self.synthesis is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "No TTS engine is available. Run `bash scripts/bootstrap.sh` "
                    "to provision engine environments, then install a voice."
                ),
            )
        return self.synthesis

    def require_transcription(self) -> TranscriptionService:
        """The transcription service, or a 503 explaining what is missing."""
        if self.transcription is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "No speech-recognition engine is available. Run "
                    "`bash scripts/bootstrap.sh` to provision engine "
                    "environments, then install a model."
                ),
            )
        return self.transcription

    # -- cleanup configuration ------------------------------------------------

    @property
    def credentials(self) -> CredentialStore:
        """Where the cleanup endpoint's API key is kept."""
        return CredentialStore(self.settings.data_dir)

    def cleanup_settings(self) -> CleanupSettings:
        """Current cleanup settings, read fresh.

        Read from disk on each call rather than cached: the settings file is
        small, and a cached copy would let the UI and the transcription path
        disagree about whether cleanup is on after a change.
        """
        return load_settings(self.settings.data_dir)

    def cleanup_rules(self) -> CleanupRules:
        """The rules-pass configuration currently in force."""
        return self.cleanup_settings().to_rules()

    def cleanup_config_read(self) -> CleanupConfigRead:
        """Settings as returned to a client. Never includes the key."""
        current = self.cleanup_settings()
        tier = classify_endpoint(current.base_url) if current.base_url else None

        return CleanupConfigRead(
            enabled=current.enabled,
            base_url=current.base_url,
            model=current.model,
            has_api_key=self.credentials.get() is not None,
            tier=tier,
            tier_description=(
                describe_tier(tier, current.base_url or "")
                if tier is not None
                else None
            ),
            remove_fillers=current.remove_fillers,
            replacements=dict(current.replacements),
        )

    def cleanup_config_write(self, payload: CleanupConfigWrite) -> None:
        """Persist settings, keeping the credential out of the file."""
        current = self.cleanup_settings()
        current.enabled = payload.enabled
        current.base_url = payload.base_url or None
        current.model = payload.model or None
        current.remove_fillers = payload.remove_fillers
        current.replacements = dict(payload.replacements)
        if payload.acknowledged and payload.base_url:
            current.acknowledged_url = payload.base_url

        save_settings(self.settings.data_dir, current)

        # None means "leave it alone"; an empty string means "clear it". A
        # settings screen that does not re-send the key must not erase it.
        if payload.api_key is not None:
            self.credentials.set(payload.api_key)


def get_resources(request: Request) -> AppResources:
    """Pull the startup-built resources off the application state."""
    resources = getattr(request.app.state, "resources", None)
    if not isinstance(resources, AppResources):  # pragma: no cover - wiring bug
        raise RuntimeError("application resources were not initialised")
    return resources


def get_settings_from_app(request: Request) -> Settings:
    return get_resources(request).settings


ResourcesDep = Annotated[AppResources, Depends(get_resources)]
SettingsDep = Annotated[Settings, Depends(get_settings_from_app)]
