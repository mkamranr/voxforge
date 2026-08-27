"""Contract test for GET /healthz.

Spec section 10 requires one smoke test per router asserting status codes and
response shape, running in under five seconds and gating every commit.

``HealthResponse`` is a compatibility contract: an already-installed Tauri shell
polls this during startup, so a field may be added but never removed or renamed.
The shape assertions here are what make that promise enforceable.
"""

from __future__ import annotations

import platform
import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from voxforge_api import __version__
from voxforge_core import Settings

EXPECTED_FIELDS = {
    "status",
    "version",
    "uptime_seconds",
    "python_version",
    "platform",
    "data_dir",
}


def test_healthz_returns_200(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200


def test_healthz_response_shape_is_exact(client: TestClient) -> None:
    """Exact, not a subset: an unannounced extra field is a contract change."""
    body = client.get("/healthz").json()
    assert set(body) == EXPECTED_FIELDS


def test_healthz_field_types(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert isinstance(body["version"], str)
    assert isinstance(body["uptime_seconds"], float | int)
    assert isinstance(body["python_version"], str)
    assert isinstance(body["platform"], str)
    assert isinstance(body["data_dir"], str)


def test_healthz_reports_the_backend_version(client: TestClient) -> None:
    assert client.get("/healthz").json()["version"] == __version__


def test_healthz_uptime_is_non_negative(client: TestClient) -> None:
    assert client.get("/healthz").json()["uptime_seconds"] >= 0.0


def test_healthz_python_version_is_semver_like(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert re.fullmatch(r"\d+\.\d+\.\d+", body["python_version"])
    assert body["python_version"] == platform.python_version()


def test_healthz_platform_tag_matches_engine_manifest_format(
    client: TestClient,
) -> None:
    """Must line up with the ``platforms`` values in engine manifests (spec §5)."""
    assert client.get("/healthz").json()["platform"] == (
        f"{sys.platform}-{platform.machine()}"
    )


def test_healthz_reports_the_injected_data_dir(
    client: TestClient, settings: Settings
) -> None:
    assert client.get("/healthz").json()["data_dir"] == str(settings.data_dir)


def test_lifespan_creates_the_data_directory_tree(
    client: TestClient, settings: Settings
) -> None:
    client.get("/healthz")
    assert settings.models_dir.is_dir()
    assert settings.voices_dir.is_dir()


def test_unknown_route_returns_404(client: TestClient) -> None:
    assert client.get("/does-not-exist").status_code == 404


def test_healthz_rejects_post(client: TestClient) -> None:
    assert client.post("/healthz").status_code == 405


def test_openapi_schema_documents_healthz(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    assert "/healthz" in schema["paths"]
    assert "get" in schema["paths"]["/healthz"]


def test_app_never_touches_the_real_home_data_dir(
    client: TestClient, settings: Settings
) -> None:
    """Regression test for the M0 lifespan bug.

    ``_lifespan`` originally called the cached ``get_settings()`` instead of
    reading ``app.state.settings``, so injected settings were ignored and the
    startup hook created ``~/.voxforge`` on the developer's machine during every
    test run. Spec section 10 requires the test that would have caught it.
    """
    real_home_data_dir = Path.home() / ".voxforge"
    existed_before = real_home_data_dir.exists()

    client.get("/healthz")

    assert settings.data_dir.is_dir(), "injected data dir should have been created"
    assert not settings.data_dir.is_relative_to(Path.home() / ".voxforge")
    if not existed_before:
        assert not real_home_data_dir.exists(), (
            "startup created the real home data directory despite injected settings"
        )
