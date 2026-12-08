"""Configuration resolution."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from voxforge_core.config import (
    CONTAINER_BIND_HOST,
    DEFAULT_PORT,
    EXPOSED_BIND_HOST,
    LOOPBACK_HOST,
    MIN_API_KEY_LENGTH,
    Settings,
    get_settings,
)


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    get_settings.cache_clear()


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOXFORGE_PORT", raising=False)
    settings = Settings(_env_file=None)
    assert settings.port == DEFAULT_PORT
    assert settings.host == LOOPBACK_HOST
    assert settings.log_level == "info"
    assert settings.json_logs is False


def test_port_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_PORT", "9123")
    assert Settings(_env_file=None).port == 9123


@pytest.mark.parametrize("port", [0, 1, 80, 443, 1023, 65536, 99999, -1])
def test_rejects_ports_outside_the_unprivileged_range(port: int) -> None:
    """Below 1024 would require elevated privileges; above 65535 is invalid."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, port=port)


@pytest.mark.parametrize("port", [1024, 8756, 65535])
def test_accepts_valid_ports(port: int) -> None:
    assert Settings(_env_file=None, port=port).port == port


def test_host_is_loopback_and_not_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec section 7: what clients are told to use is always loopback.

    ``host`` is a property, so an env var cannot reach it and the extra field is
    ignored rather than applied.
    """
    monkeypatch.setenv("VOXFORGE_HOST", "0.0.0.0")  # noqa: S104
    assert Settings(_env_file=None).host == LOOPBACK_HOST


def test_the_host_runtime_binds_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOXFORGE_RUNTIME", raising=False)
    settings = Settings(_env_file=None)
    assert settings.runtime == "host"
    assert settings.bind_host == LOOPBACK_HOST


def test_the_container_runtime_binds_the_containers_interfaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-018: the boundary moves to the loopback-only port publish."""
    monkeypatch.setenv("VOXFORGE_RUNTIME", "container")
    settings = Settings(_env_file=None)
    assert settings.bind_host == CONTAINER_BIND_HOST
    # What clients are told to use does not change.
    assert settings.host == LOOPBACK_HOST


def test_no_variable_widens_the_bind_on_a_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VOXFORGE_RUNTIME", raising=False)
    for name in ("VOXFORGE_HOST", "VOXFORGE_BIND_HOST"):
        monkeypatch.setenv(name, "0.0.0.0")  # noqa: S104
    assert Settings(_env_file=None).bind_host == LOOPBACK_HOST


def test_an_unknown_runtime_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_RUNTIME", "kubernetes")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_base_url_uses_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_PORT", "8080")
    assert Settings(_env_file=None).base_url == "http://127.0.0.1:8080"


def test_data_dir_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path))
    assert Settings(_env_file=None).data_dir == tmp_path.resolve()


def test_data_dir_is_resolved_absolute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, data_dir=Path("relative-dir"))
    assert settings.data_dir.is_absolute()
    assert settings.data_dir == (tmp_path / "relative-dir").resolve()


def test_data_dir_expands_tilde() -> None:
    settings = Settings(_env_file=None, data_dir=Path("~/vf-home"))
    assert settings.data_dir == (Path.home() / "vf-home").resolve()


def test_derived_directories_sit_under_data_dir(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    for derived in (
        settings.models_dir,
        settings.projects_dir,
        settings.voices_dir,
        settings.logs_dir,
    ):
        assert derived.is_relative_to(tmp_path.resolve())


def test_ensure_data_dirs_creates_the_tree(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "fresh")
    settings.ensure_data_dirs()
    assert settings.models_dir.is_dir()
    assert settings.projects_dir.is_dir()
    assert settings.voices_dir.is_dir()
    assert settings.logs_dir.is_dir()


def test_ensure_data_dirs_is_idempotent(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path / "fresh")
    settings.ensure_data_dirs()
    settings.ensure_data_dirs()
    assert settings.data_dir.is_dir()


def test_settings_are_frozen(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    with pytest.raises(ValidationError):
        settings.port = 9999  # type: ignore[misc]


def test_invalid_log_level_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="verbose")  # type: ignore[arg-type]


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_PORT", "8756")
    first = get_settings()
    monkeypatch.setenv("VOXFORGE_PORT", "9999")
    assert get_settings() is first
    get_settings.cache_clear()
    assert get_settings().port == 9999


def test_engine_scratch_files_live_on_the_data_volume(tmp_path: Path) -> None:
    """ADR-018: an engine in another container cannot see the backend's /tmp."""
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert settings.scratch_dir.is_relative_to(settings.data_dir)
    settings.ensure_data_dirs()
    assert settings.scratch_dir.is_dir()


def test_engines_are_discovered_in_the_repository_by_default(tmp_path: Path) -> None:
    from voxforge_core.runtime import engines_root

    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert engines_root(settings, tmp_path) == tmp_path / "services" / "engines"


def test_the_image_can_point_discovery_at_its_manifests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from voxforge_core.runtime import engines_root

    monkeypatch.setenv("VOXFORGE_ENGINES_DIR", str(tmp_path / "engines"))
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert engines_root(settings, Path("/elsewhere")) == tmp_path / "engines"


KEY = "k" * MIN_API_KEY_LENGTH


def test_exposure_widens_the_bind_on_a_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR-029: the one way off loopback, and it brings the gates with it."""
    monkeypatch.delenv("VOXFORGE_RUNTIME", raising=False)
    settings = Settings(_env_file=None, expose=True, api_key=KEY)
    assert settings.bind_host == EXPOSED_BIND_HOST
    # What local clients are told to use does not change.
    assert settings.host == LOOPBACK_HOST


def test_exposure_does_not_change_the_container_bind() -> None:
    settings = Settings(_env_file=None, runtime="container", expose=True, api_key=KEY)
    assert settings.bind_host == CONTAINER_BIND_HOST


def test_exposure_without_a_key_is_refused() -> None:
    with pytest.raises(ValidationError, match="needs VOXFORGE_API_KEY"):
        Settings(_env_file=None, expose=True)


def test_a_short_key_is_refused() -> None:
    with pytest.raises(ValidationError, match="at least"):
        Settings(_env_file=None, api_key="k" * (MIN_API_KEY_LENGTH - 1))


def test_the_key_is_never_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_API_KEY", KEY)
    settings = Settings(_env_file=None)
    assert KEY not in repr(settings)
    assert KEY not in str(settings.model_dump())


def test_origins_are_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "VOXFORGE_ALLOWED_ORIGINS", "https://a.example, https://b.example"
    )
    assert Settings(_env_file=None).allowed_origins == (
        "https://a.example",
        "https://b.example",
    )
