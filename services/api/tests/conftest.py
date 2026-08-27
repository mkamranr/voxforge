"""Shared fixtures for API tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voxforge_api.app import create_app
from voxforge_core import Settings, get_settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointed at a throwaway data directory, with no worker.

    Tests must never touch the real ``~/.voxforge``; the lifespan handler
    creates directories, a database, and a model cache on startup.

    ``manage_worker=False`` because the lifespan otherwise spawns a real
    subprocess per test. That took this suite from six seconds to a hundred,
    and every one of those workers was polling the same SQLite file for work
    that no test submits. A test that wants a worker starts one itself.
    """
    return Settings(
        _env_file=None, data_dir=tmp_path / "voxforge-data", manage_worker=False
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    get_settings.cache_clear()
    app = create_app(settings=settings)
    with TestClient(app) as test_client:
        yield test_client
    get_settings.cache_clear()
