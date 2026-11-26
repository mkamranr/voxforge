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


@pytest.fixture
def tmp_video(tmp_path: Path) -> str:
    """A file that exists. Its contents never reach ffmpeg in a contract test."""
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 1024)
    return str(path)


@pytest.fixture
def seeded_segment(client: TestClient, settings: Settings, tmp_video: str) -> str:
    """A dub with one segment already in it, as the pipeline would leave it.

    Written directly rather than by running the job: these are contract tests
    for the routes, and the stage that fills this table has its own.
    """
    from voxforge_core.db.base import create_database_engine, session_scope
    from voxforge_core.db.models import DubSegment

    response = client.post(
        "/v1/dubs", json={"source_path": tmp_video, "target_language": "de"}
    )
    dub_id = str(response.json()["id"])

    engine = create_database_engine(settings.database_path)
    with session_scope(engine) as session:
        session.add(
            DubSegment(
                dub_id=dub_id,
                index=0,
                start_seconds=0.0,
                end_seconds=2.5,
                source_text="Hello there.",
                content_address="seeded",
            )
        )
    return dub_id
