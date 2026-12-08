"""Runtime configuration.

The backend binds to loopback only (spec section 7) unless it is **exposed**
(ADR-029): ``VOXFORGE_EXPOSE=1``, which is refused without a durable
``VOXFORGE_API_KEY``. Exposed, every request needs the key or, for
consumption routes, the share PIN. Nothing else widens the bind: the address
is derived from the runtime and the exposure flag, never read as a setting.

**The container runtime (ADR-018) does not change that boundary; it moves it.**
Inside a container, loopback is the container's own, which nothing outside can
reach -- so the backend binds every interface *of the container*, and the
boundary becomes the port publish in ``compose.yaml``, which names
``127.0.0.1`` and is held to it by a test. ``compose.headless.yaml`` widens the
publish and sets the exposure flag together.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from voxforge_core.paths import default_data_dir

__all__ = [
    "CONTAINER_BIND_HOST",
    "DEFAULT_PORT",
    "EXPOSED_BIND_HOST",
    "LOOPBACK_HOST",
    "MIN_API_KEY_LENGTH",
    "Settings",
    "get_settings",
]

#: The only address the backend ever binds on a host. See module docstring.
LOOPBACK_HOST: Final[str] = "127.0.0.1"

#: Every interface of the *container* -- not of the host. See module docstring.
CONTAINER_BIND_HOST: Final[str] = "0.0.0.0"  # noqa: S104

#: Every interface of the host, used only when exposed (ADR-029).
EXPOSED_BIND_HOST: Final[str] = "0.0.0.0"  # noqa: S104

#: Shortest API key accepted. Long enough that guessing is not a plan; the
#: docs show how to make one.
MIN_API_KEY_LENGTH: Final[int] = 32

#: Chosen to sit outside the IANA ephemeral range and away from common dev
#: ports (3000, 5173, 8000, 8080) so a stray VoxForge process is identifiable.
DEFAULT_PORT: Final[int] = 8756

LogLevel = Literal["debug", "info", "warning", "error", "critical"]
Runtime = Literal["host", "container"]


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

    engines_dir: Path | None = Field(
        default=None,
        description=(
            "Directory holding one sub-directory per engine, each with a "
            "manifest.yaml. Unset means services/engines in the repository. "
            "The api image sets it, because it ships the manifests and not "
            "the repository (ADR-018)."
        ),
    )

    ffmpeg_dir: Path | None = Field(
        default=None,
        description=(
            "Directory holding ffmpeg and ffprobe. The api image sets it to the "
            "pinned LGPL build it ships (ADR-021). Unset means PATH, which is "
            "for host test runs."
        ),
    )

    max_upload_bytes: int = Field(
        default=8 * 1024**3,
        gt=0,
        description=(
            "Largest file POST /v1/dubs/uploads accepts. 8 GiB covers a "
            "feature film at broadcast bitrate; past that, mount the folder "
            "instead (the media bind mount)."
        ),
    )

    voice_aliases: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Names the OpenAI-compatible routes accept for a voice profile, "
            'as JSON: {"alloy": "Narrator"}. Values are profile names or ids. '
            "Empty by default: OpenAI's built-in names are never mapped "
            "silently (ADR-027)."
        ),
    )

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

    runtime: Runtime = Field(
        default="host",
        description=(
            "How the backend and its engines are deployed (ADR-018). "
            "`container` is set by the images; `host` is the test suite and "
            "a developer running the backend from a virtual environment."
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

    expose: bool = Field(
        default=False,
        description=(
            "Reachable beyond loopback (ADR-029). Every request then needs the "
            "API key or, for consumption routes, the share PIN, local ones too. "
            "Refused without api_key."
        ),
    )

    api_key: SecretStr | None = Field(
        default=None,
        description=(
            "The durable key that opens every route when exposed. Environment "
            f"only; at least {MIN_API_KEY_LENGTH} characters."
        ),
    )

    # NoDecode: the variable is comma-separated, not JSON.
    allowed_origins: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(),
        description=(
            "Extra CORS origins when exposed, comma-separated. The app's own "
            "origins are always allowed."
        ),
    )

    mcp_allowed_hosts: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(),
        description=(
            "Host headers /mcp accepts besides loopback with this port, "
            "comma-separated host:port (ADR-028). The check is against DNS "
            "rebinding, on loopback only; exposed, the API key does it."
        ),
    )

    @field_validator("allowed_origins", "mcp_allowed_hosts", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(part.strip() for part in value.split(",") if part.strip())
        return value

    @model_validator(mode="after")
    def _exposure_needs_a_key(self) -> Settings:
        key = self.api_key.get_secret_value() if self.api_key is not None else None
        if key is not None and len(key) < MIN_API_KEY_LENGTH:
            raise ValueError(
                f"VOXFORGE_API_KEY must be at least {MIN_API_KEY_LENGTH} characters"
            )
        if self.expose and key is None:
            raise ValueError(
                "VOXFORGE_EXPOSE needs VOXFORGE_API_KEY: an exposed backend with "
                "no key could not be administered, and would be tempted to "
                "trust the share PIN for it (ADR-029)"
            )
        return self

    @property
    def host(self) -> str:
        """Always loopback: the address clients use. Not a setting."""
        return LOOPBACK_HOST

    @property
    def bind_host(self) -> str:
        """The address the server binds, derived from the runtime and exposure.

        Loopback on a host, or every interface when exposed (ADR-029).
        Inside a container, every interface of the container, because the
        container's loopback is unreachable from anywhere -- including from
        the host port publish that is the real boundary there.
        """
        if self.runtime == "container":
            return CONTAINER_BIND_HOST
        return EXPOSED_BIND_HOST if self.expose else LOOPBACK_HOST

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

    @property
    def uploads_dir(self) -> Path:
        """Files sent to ``POST /v1/dubs/uploads``, under generated names."""
        return self.data_dir / "media" / "uploads"

    @property
    def exports_dir(self) -> Path:
        """Finished dubs, one folder per project. Stage 9 writes here."""
        return self.data_dir / "exports"

    @property
    def scratch_dir(self) -> Path:
        """Transient files handed to an engine: the audio side channel.

        Under the data directory rather than the system temp directory,
        because in the container runtime the engine runs in another container
        and sees only the shared volume (ADR-018). A path in the backend's own
        ``/tmp`` would name a file the engine cannot open.
        """
        return self.data_dir / "scratch"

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
            self.scratch_dir,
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
