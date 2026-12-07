"""Contract tests for /v1/books and /v1/batches (ADR-026)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from voxforge_core import Settings
from voxforge_core.longform.store import record_export

SCRIPT = (
    "---\ntitle: The Hall\nauthor: Ann\n---\n\n# One\n\nIt was dark.\n\n@bo: Hello?\n"
)


def _voice(client: TestClient, name: str = "Narrator") -> str:
    response = client.post(
        "/v1/voices",
        json={
            "name": name,
            "engine_id": "piper",
            "engine_voice_id": "en_US-lessac-medium",
            "consent_class": "synthetic",
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


@pytest.fixture
def script_file(tmp_path: Path) -> Path:
    path = tmp_path / "hall.voxscript"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


@pytest.fixture
def book(client: TestClient, script_file: Path) -> dict[str, object]:
    response = client.post("/v1/books", json={"source_path": str(script_file)})
    assert response.status_code == 201, response.text
    return dict(response.json())


class TestImport:
    def test_from_a_path(self, book: dict[str, object]) -> None:
        assert book["title"] == "The Hall"
        assert book["author"] == "Ann"
        assert book["source_kind"] == "script"
        assert book["chapter_count"] == 1
        assert book["paragraph_count"] == 2
        assert book["speakers"] == ["narrator", "bo"]
        assert book["missing_cast"] == ["narrator", "bo"]
        assert book["chapters"] == [
            {"title": "One", "paragraphs": 2, "speakers": ["bo", "narrator"]}
        ]
        assert str(book["script"]).startswith("---\ntitle: The Hall")

    def test_upload(self, client: TestClient) -> None:
        response = client.post(
            "/v1/books/upload",
            files={"file": ("tale.md", b"# A\n\nOnce.\n", "text/markdown")},
        )
        assert response.status_code == 201, response.text
        assert response.json()["source_kind"] == "markdown"
        assert response.json()["source_label"] == "tale.md"

    def test_upload_without_watermark_needs_a_reason(self, client: TestClient) -> None:
        response = client.post(
            "/v1/books/upload",
            files={"file": ("tale.md", b"# A\n\nOnce.\n", "text/markdown")},
            data={"watermark": "false"},
        )
        assert response.status_code == 422
        assert "explicit reason" in response.json()["detail"]

    @pytest.mark.parametrize(
        ("name", "data", "fragment"),
        [
            ("x.docx", b"x", "not '.docx'"),
            ("scan.pdf", b"%PDF-1.4 junk", "cannot be read as a PDF"),
            ("bad.voxscript", b"@ nope", "line 1"),
        ],
    )
    def test_refusals_are_422(
        self, client: TestClient, name: str, data: bytes, fragment: str
    ) -> None:
        response = client.post("/v1/books/upload", files={"file": (name, data)})
        assert response.status_code == 422
        assert fragment in response.json()["detail"]

    def test_a_missing_path(self, client: TestClient, tmp_path: Path) -> None:
        response = client.post(
            "/v1/books", json={"source_path": str(tmp_path / "none.epub")}
        )
        assert response.status_code == 422
        assert "not a file" in response.json()["detail"]

    def test_cast_at_import_is_checked_first(
        self, client: TestClient, script_file: Path
    ) -> None:
        response = client.post(
            "/v1/books",
            json={"source_path": str(script_file), "cast": {"narrator": "nope"}},
        )
        assert response.status_code == 422
        assert client.get("/v1/books").json() == []


class TestEditing:
    def test_script_round_trip_and_errors(
        self, client: TestClient, book: dict[str, object]
    ) -> None:
        url = f"/v1/books/{book['id']}/script"
        saved = client.put(url, json={"script": "# New\n\nText.\n"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["chapters"][0]["title"] == "New"

        bad = client.put(url, json={"script": "fine\n\n@ broken"})
        assert bad.status_code == 422
        assert bad.json()["line"] == 3
        assert "needs '@name:'" in bad.json()["message"]
        assert (
            client.get(f"/v1/books/{book['id']}").json()["chapters"][0]["title"]
            == "New"
        )

    def test_cast(self, client: TestClient, book: dict[str, object]) -> None:
        narrator, bo = _voice(client), _voice(client, "Bo")
        url = f"/v1/books/{book['id']}/cast"
        response = client.put(url, json={"cast": {"Narrator": narrator, "bo": bo}})
        assert response.status_code == 200, response.text
        assert response.json()["cast"] == {"narrator": narrator, "bo": bo}
        assert response.json()["missing_cast"] == []
        assert client.put(url, json={"cast": {"x y": narrator}}).status_code == 422
        assert client.put("/v1/books/nope/cast", json={"cast": {}}).status_code == 404


class TestRender:
    def test_refused_until_every_speaker_has_a_voice(
        self, client: TestClient, book: dict[str, object]
    ) -> None:
        url = f"/v1/books/{book['id']}/render"
        refused = client.post(url)
        assert refused.status_code == 409
        assert "narrator, bo" in refused.json()["detail"]

        narrator = _voice(client)
        client.put(
            f"/v1/books/{book['id']}/cast",
            json={"cast": {"narrator": narrator, "bo": narrator}},
        )
        queued = client.post(url)
        assert queued.status_code == 202, queued.text
        job_id = queued.json()["job_id"]
        assert client.post(url).json()["job_id"] == job_id
        job = client.get(f"/v1/jobs/{job_id}").json()
        assert job["kind"] == "narrate"
        assert client.get(f"/v1/books/{book['id']}").json()["last_job_id"] == job_id


class TestDownloads:
    def test_nothing_before_a_render(
        self, client: TestClient, book: dict[str, object]
    ) -> None:
        assert client.get(f"/v1/books/{book['id']}/export").status_code == 404
        assert client.get(f"/v1/books/{book['id']}/cover").status_code == 404
        marks = client.get(f"/v1/books/{book['id']}/export/chapters")
        assert marks.status_code == 404

    def test_the_export_and_its_provenance(
        self, client: TestClient, book: dict[str, object], settings: Settings
    ) -> None:
        book_id = str(book["id"])
        folder = settings.data_dir / "books" / book_id / "export"
        folder.mkdir(parents=True)
        (folder / "x.m4b").write_bytes(b"m4b")
        (folder / "x.m4b.voxforge.json").write_text(
            '{"book": {"chapters": ["One", "Two"], "chapter_starts": [0.0, 61.5]}}',
            encoding="utf-8",
        )
        record_export(client.app.state.resources.db, book_id, folder / "x.m4b", "a")  # type: ignore[attr-defined]

        export = client.get(f"/v1/books/{book_id}/export")
        assert export.status_code == 200
        assert export.content == b"m4b"
        assert 'filename="the-hall.m4b"' in export.headers["content-disposition"]
        assert client.get(f"/v1/books/{book_id}/export/provenance").status_code == 200
        marks = client.get(f"/v1/books/{book_id}/export/chapters")
        assert marks.json() == [
            {"title": "One", "start_seconds": 0.0},
            {"title": "Two", "start_seconds": 61.5},
        ]

    def test_a_path_outside_the_book_is_never_served(
        self, client: TestClient, book: dict[str, object], tmp_path: Path
    ) -> None:
        outside = tmp_path / "secret.m4b"
        outside.write_bytes(b"secret")
        record_export(client.app.state.resources.db, str(book["id"]), outside, "a")  # type: ignore[attr-defined]
        assert client.get(f"/v1/books/{book['id']}/export").status_code == 404


class TestListAndDelete:
    def test(self, client: TestClient, book: dict[str, object]) -> None:
        assert [b["id"] for b in client.get("/v1/books").json()] == [book["id"]]
        assert client.delete(f"/v1/books/{book['id']}").status_code == 204
        assert client.get(f"/v1/books/{book['id']}").status_code == 404
        assert client.delete(f"/v1/books/{book['id']}").status_code == 404


class TestBatches:
    def test_submit_and_read(self, client: TestClient, tmp_path: Path) -> None:
        narrator = _voice(client)
        good = tmp_path / "a.txt"
        good.write_text("# A\n\nOne.\n", encoding="utf-8")
        response = client.post(
            "/v1/batches",
            json={
                "source_paths": [str(good), str(tmp_path / "missing.epub")],
                "cast": {"narrator": narrator},
                "label": "Shelf",
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["label"], body["state"]) == ("Shelf", "running")
        assert [item["state"] for item in body["items"]] == ["queued", "refused"]
        assert "missing.epub is not a file" in body["items"][1]["error"]

        read = client.get(f"/v1/batches/{body['id']}")
        assert read.status_code == 200
        assert [b["id"] for b in client.get("/v1/batches").json()] == [body["id"]]
        assert client.get("/v1/batches/nope").status_code == 404

    def test_a_bad_cast_refuses_the_whole_batch(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        good = tmp_path / "a.txt"
        good.write_text("Text.", encoding="utf-8")
        response = client.post(
            "/v1/batches",
            json={"source_paths": [str(good)], "cast": {"narrator": "nope"}},
        )
        assert response.status_code == 422
        assert client.get("/v1/books").json() == []
