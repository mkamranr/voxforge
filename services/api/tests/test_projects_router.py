"""``/v1/projects``: export and open ``.voxproj`` (ADR-030)."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from voxforge_core import Settings
from voxforge_core.db.base import session_scope
from voxforge_core.db.books import BookProject


@pytest.fixture
def running(settings: Settings) -> Iterator[TestClient]:
    from voxforge_api.app import create_app

    with TestClient(create_app(settings=settings)) as client:
        yield client


def _book(client: TestClient) -> str:
    voice = client.post(
        "/v1/voices",
        json={
            "name": "Narrator",
            "engine_id": "piper",
            "engine_voice_id": "en_US-lessac-medium",
            "consent_class": "licensed",
            "consent_reference": "Blizzard Challenge 2011 corpus",
        },
    ).json()["id"]
    db = client.app.state.resources.db  # type: ignore[attr-defined]
    with session_scope(db) as session:
        book = BookProject(
            title="Two Rooms",
            author="",
            source_kind="script",
            source_label="two.txt",
            script="# Two Rooms\n\n## One\n\nIt was quiet.\n",
            cast_json=json.dumps({"narrator": voice}),
        )
        session.add(book)
        session.flush()
        return book.id


def test_export_then_open(
    running: TestClient, settings: Settings, tmp_path: object
) -> None:
    book_id = _book(running)
    exported = running.get(f"/v1/projects/book/{book_id}/export")
    assert exported.status_code == 200
    assert exported.headers["content-type"] == "application/zip"
    assert exported.content.startswith(b"PK")

    from voxforge_api.app import create_app

    elsewhere = settings.model_copy(
        update={"data_dir": settings.data_dir.parent / "else"}
    )
    with TestClient(create_app(settings=elsewhere)) as other:
        opened = other.post(
            "/v1/projects/import",
            files={"file": ("two.voxproj", exported.content, "application/zip")},
        )
        assert opened.status_code == 201, opened.text
        assert opened.json()["kind"] == "book"
        (voice,) = other.get("/v1/voices").json()
        assert voice["consent_class"] == "licensed"
        assert "two.voxproj" in voice["imported_from"]


def test_a_missing_project_is_404(running: TestClient) -> None:
    assert running.get("/v1/projects/dub/nope/export").status_code == 404


def test_a_bad_file_is_422(running: TestClient) -> None:
    response = running.post(
        "/v1/projects/import",
        files={"file": ("x.voxproj", b"not a zip", "application/zip")},
    )
    assert response.status_code == 422
    assert "not a valid zip" in response.json()["detail"]
