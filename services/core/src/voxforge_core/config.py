"""Runtime configuration.

The backend binds to loopback only (spec section 7). That is deliberately not
configurable here: the two gates for non-loopback access -- a per-session share
PIN for consumption routes and a durable API key for everything -- land in M8,
and until they exist there must be no way to expose the process to a network.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Final, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from voxforge_core.paths import default_data_dir

__all__ = ["DEFAULT_PORT", "LOOPBACK_HOST", "Settings", "get_settings"]

#: The only address the backend ever binds. See module docstring.
LOOPBACK_HOST: Final[str] = "127.0.0.1"

#: Chosen to sit outside the IANA ephemeral range and away from common dev
#: ports (3000, 5173, 8000, 8080) so a stray VoxForge process is identifiable.
DEFAULT_PORT: Final[int] = 8756

LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """Configuration resolved from ``VOXFORGE_*`` environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="VOXFORGE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    port: int = Field(
        default=DEFAULT_PORT,
        ge=1024,
        le=65535,
        description="Loopback port for the HTTP API. Ports below 1024 are "
        "rejected so the backend never needs elevated privileges.",
    )

    data_dir: Path = Field(
        default_factory=default_data_dir,
        description="Root for projects, voices, models, logs, and the database.",
    )

    log_level: LogLevel = Field(default="info")

    json_logs: bool = Field(
        default=False,
        description="Structured JSON logs, behind a flag per gap G6.",
    )

    observability: bool = Field(
        default=False,
        description=(
            "Expose /metrics and /v1/debug/traces and record spans "
            "(ADR-017). Off by default. Nothing is transmitted either way -- "
            "there is no exporter in the tree -- so this gates the endpoints "
            "and the recording cost, not a privacy boundary."
        ),
    )

    manage_worker: bool = Field(
        default=True,
        description=(
            "Whether the backend spawns and supervises the job worker "
            "(ADR-015). Off for the API test suite, which would otherwise "
            "start a real subprocess per test, and for a developer running "
            "`voxforge-worker` by hand in another terminal."
        ),
    )

    @property
    def host(self) -> str:
        """Always loopback. Not a setting -- see the module docstring."""
        return LOOPBACK_HOST

    @property
    def base_url(self) -> str:
        """Loopback URL the desktop shell and CLI connect to."""
        return f"http://{self.host}:{self.port}"

    @property
    def models_dir(self) -> Path:
        """Content-addressed model cache root."""
        return self.data_dir / "models"

    @property
    def projects_dir(self) -> Path:
        """Root for ``.voxproj`` project directories."""
        return self.data_dir / "projects"

    @property
    def voices_dir(self) -> Path:
        """Root for voice profiles and their consent records."""
        return self.data_dir / "voices"

    @property
    def database_path(self) -> Path:
        """SQLite database file. See ADR-010."""
        return self.data_dir / "voxforge.db"

    @property
    def takes_dir(self) -> Path:
        """Rendered audio for every take. Append-only in practice."""
        return self.data_dir / "takes"

    @property
    def logs_dir(self) -> Path:
        """Root for application and pipeline logs."""
        return self.data_dir / "logs"

    @field_validator("data_dir")
    @classmethod
    def _resolve_data_dir(cls, value: Path) -> Path:
        """Expand ``~`` and resolve to an absolute path.

        Relative data directories would resolve against the process working
        directory, which differs between a terminal launch and a Tauri sidecar
        launch. Resolving here removes that class of bug.
        """
        return Path(value).expanduser().resolve()

    def ensure_data_dirs(self) -> None:
        """Create the data directory tree if it does not exist. Idempotent."""
        for directory in (
            self.data_dir,
            self.models_dir,
            self.projects_dir,
            self.voices_dir,
            self.takes_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton.

    Cached because settings are frozen and reading the environment repeatedly
    during request handling is waste. Tests that need different values should
    call ``get_settings.cache_clear()``.
    """
    return Settings()
