"""Getting media in and out: uploads, the dubbed file, its provenance."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voxforge_api.app import create_app
from voxforge_core import Settings, get_settings
from voxforge_core.audio.provenance import manifest_path_for
from voxforge_core.db.base import create_database_engine, session_scope
from voxforge_core.db.dubs import Dub


class TestUpload:
    def test_lands_under_a_generated_name_in_the_uploads_folder(
        self, client: TestClient, settings: Settings
    ) -> None:
        response = client.post(
            "/v1/dubs/uploads", files={"file": ("My Clip.MP4", b"\0" * 5000)}
        )

        assert response.status_code == 201, response.text
        body = response.json()
        stored = Path(body["source_path"])
        assert stored.parent == settings.uploads_dir
        assert stored.suffix == ".mp4"
        assert "Clip" not in stored.name
        assert stored.read_bytes() == b"\0" * 5000
        assert body["size_bytes"] == 5000
        assert body["original_name"] == "My Clip.MP4"

    def test_a_hostile_filename_cannot_choose_the_path(
        self, client: TestClient, settings: Settings
    ) -> None:
        response = client.post(
            "/v1/dubs/uploads", files={"file": ("../../../etc/evil.mp4", b"x")}
        )

        assert response.status_code == 201
        stored = Path(response.json()["source_path"])
        assert stored.parent == settings.uploads_dir
        assert "evil" not in stored.name

    def test_a_file_that_cannot_be_dubbed_is_refused(self, client: TestClient) -> None:
        response = client.post(
            "/v1/dubs/uploads", files={"file": ("notes.txt", b"hello")}
        )
        assert response.status_code == 415

    def test_an_empty_file_is_refused_and_nothing_is_kept(
        self, client: TestClient, settings: Settings
    ) -> None:
        response = client.post("/v1/dubs/uploads", files={"file": ("a.mp4", b"")})
        assert response.status_code == 422
        assert list(settings.uploads_dir.iterdir()) == []

    def test_an_upload_can_be_dubbed(self, client: TestClient) -> None:
        stored = client.post(
            "/v1/dubs/uploads", files={"file": ("a.mp4", b"\0" * 64)}
        ).json()["source_path"]

        response = client.post(
            "/v1/dubs", json={"source_path": stored, "target_language": "de"}
        )
        assert response.status_code == 201, response.text


@pytest.fixture
def small_client(tmp_path: Path) -> Iterator[tuple[TestClient, Settings]]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        manage_worker=False,
        max_upload_bytes=1000,
    )
    get_settings.cache_clear()
    with TestClient(create_app(settings=settings)) as client:
        yield client, settings
    get_settings.cache_clear()


def test_an_upload_past_the_cap_is_refused_and_removed(
    small_client: tuple[TestClient, Settings],
) -> None:
    client, settings = small_client
    response = client.post(
        "/v1/dubs/uploads", files={"file": ("big.mp4", b"\0" * 5000)}
    )
    assert response.status_code == 413
    assert "media folder" in response.json()["detail"]
    assert list(settings.uploads_dir.iterdir()) == []


def _finished(
    client: TestClient, settings: Settings, tmp_video: str, output: Path | None
) -> str:
    """A dub whose stage 9 wrote ``output``, with a manifest beside it."""
    dub_id = str(
        client.post(
            "/v1/dubs", json={"source_path": tmp_video, "target_language": "de"}
        ).json()["id"]
    )
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ftypisom")
        manifest_path_for(output).write_text(
            json.dumps({"watermark": {"present": True}}), encoding="utf-8"
        )
        with session_scope(create_database_engine(settings.database_path)) as s:
            row = s.get(Dub, dub_id)
            assert row is not None
            row.output_path = str(output)
    return dub_id


class TestOutput:
    def test_downloads_the_dubbed_file_under_a_readable_name(
        self, client: TestClient, settings: Settings, tmp_video: str
    ) -> None:
        output = settings.exports_dir / "d" / "clip.de.mp4"
        dub_id = _finished(client, settings, tmp_video, output)

        response = client.get(f"/v1/dubs/{dub_id}/output")

        assert response.status_code == 200
        assert response.content == b"ftypisom"
        assert 'filename="clip.de.mp4"' in response.headers["content-disposition"]

    def test_the_provenance_comes_with_it(
        self, client: TestClient, settings: Settings, tmp_video: str
    ) -> None:
        output = settings.exports_dir / "d" / "clip.de.mp4"
        dub_id = _finished(client, settings, tmp_video, output)

        response = client.get(f"/v1/dubs/{dub_id}/output/provenance")

        assert response.status_code == 200
        assert response.json()["watermark"]["present"] is True

    def test_a_dub_with_no_output_yet_says_why(
        self, client: TestClient, settings: Settings, tmp_video: str
    ) -> None:
        dub_id = _finished(client, settings, tmp_video, None)
        response = client.get(f"/v1/dubs/{dub_id}/output")
        assert response.status_code == 404
        assert "subtitles only" in response.json()["detail"]

    def test_an_unknown_dub_is_404(self, client: TestClient) -> None:
        assert client.get("/v1/dubs/nope/output").status_code == 404

    def test_never_serves_a_file_outside_the_exports_folder(
        self, client: TestClient, settings: Settings, tmp_video: str, tmp_path: Path
    ) -> None:
        dub_id = _finished(client, settings, tmp_video, tmp_path / "secret.mp4")
        assert client.get(f"/v1/dubs/{dub_id}/output").status_code == 404

    def test_a_deleted_export_is_404_not_500(
        self, client: TestClient, settings: Settings, tmp_video: str
    ) -> None:
        output = settings.exports_dir / "d" / "clip.de.mp4"
        dub_id = _finished(client, settings, tmp_video, output)
        output.unlink()
        assert client.get(f"/v1/dubs/{dub_id}/output").status_code == 404
