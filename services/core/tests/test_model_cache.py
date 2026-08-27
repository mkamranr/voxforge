"""Content-addressed blob store and resumable downloads.

The download tests use a mock transport rather than the network: spec section 9
requires an offline verification path, and a suite that reaches the internet
cannot run in it. The real download is exercised once, in the integration tests.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx2 as httpx
import pytest
from sqlalchemy import Engine

from voxforge_core.db import Base, create_database_engine
from voxforge_core.models.cache import BlobStore, hash_file
from voxforge_core.models.catalog import ModelFile, ModelSpec
from voxforge_core.models.download import DownloadError, Progress, download_file

PAYLOAD = b"x" * 5000
PAYLOAD_HASH = hashlib.sha256(PAYLOAD).hexdigest()


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    created = create_database_engine(tmp_path / "test.db")
    Base.metadata.create_all(created)
    return created


def fake_spec(tmp_path: Path) -> ModelSpec:
    return ModelSpec(
        engine_id="test-engine",
        key="test-voice",
        display_name="Test",
        languages=("en",),
        license="CC0-1.0",
        sample_rate=22050,
        files=(
            ModelFile(
                filename="voice.onnx",
                url="https://example.invalid/voice.onnx",
                sha256=PAYLOAD_HASH,
                size_bytes=len(PAYLOAD),
            ),
        ),
    )


class TestBlobStore:
    def test_stores_and_retrieves_by_content(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        source = tmp_path / "incoming.bin"
        source.write_bytes(PAYLOAD)

        content_hash = store.add(source)

        assert content_hash == PAYLOAD_HASH
        assert store.has(content_hash)
        assert store.open(content_hash).read_bytes() == PAYLOAD

    def test_the_source_is_consumed(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        source = tmp_path / "incoming.bin"
        source.write_bytes(PAYLOAD)

        store.add(source)

        assert not source.exists()

    def test_a_hash_mismatch_leaves_the_store_untouched(self, tmp_path: Path) -> None:
        """The most important behaviour here.

        If a corrupt download were stored anyway, the next run would find it
        present, skip the download, and feed garbage to an inference runtime --
        forever, because nothing would ever try again.
        """
        store = BlobStore(tmp_path)
        source = tmp_path / "incoming.bin"
        source.write_bytes(b"not what was promised")

        with pytest.raises(ValueError, match="content hash mismatch"):
            store.add(source, expected_hash=PAYLOAD_HASH)

        assert not store.has(PAYLOAD_HASH)

    def test_identical_content_is_stored_once(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        for name in ("a.bin", "b.bin"):
            source = tmp_path / name
            source.write_bytes(PAYLOAD)
            store.add(source)

        assert len(list(store.iter_blobs())) == 1

    def test_reports_total_size(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        source = tmp_path / "a.bin"
        source.write_bytes(PAYLOAD)
        store.add(source)

        assert store.total_bytes() == len(PAYLOAD)

    def test_opening_a_missing_blob_fails_here_not_later(self, tmp_path: Path) -> None:
        # Better a clear FileNotFoundError than a path handed to an inference
        # runtime that reports something inscrutable.
        with pytest.raises(FileNotFoundError):
            BlobStore(tmp_path).open("0" * 64)

    def test_verify_detects_corruption(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        source = tmp_path / "a.bin"
        source.write_bytes(PAYLOAD)
        content_hash = store.add(source)
        assert store.verify(content_hash)

        store.path_for(content_hash).write_bytes(b"rotted")
        assert not store.verify(content_hash)

    def test_remove_reports_whether_anything_was_there(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        source = tmp_path / "a.bin"
        source.write_bytes(PAYLOAD)
        content_hash = store.add(source)

        assert store.remove(content_hash) is True
        assert store.remove(content_hash) is False

    def test_shards_by_hash_prefix(self, tmp_path: Path) -> None:
        store = BlobStore(tmp_path)
        assert store.path_for(PAYLOAD_HASH).parent.name == PAYLOAD_HASH[:2]

    def test_hash_file_streams_large_input(self, tmp_path: Path) -> None:
        big = tmp_path / "big.bin"
        big.write_bytes(b"y" * (3 * 1024 * 1024))
        assert hash_file(big) == hashlib.sha256(b"y" * (3 * 1024 * 1024)).hexdigest()


class TestDownload:
    def test_downloads_a_whole_file(self, tmp_path: Path) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PAYLOAD)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = download_file(
                "https://example.invalid/f", tmp_path / "f.bin", client=client
            )

        assert result.read_bytes() == PAYLOAD

    def test_leaves_no_part_file_behind(self, tmp_path: Path) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PAYLOAD)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            download_file(
                "https://example.invalid/f", tmp_path / "f.bin", client=client
            )

        assert not (tmp_path / "f.bin.part").exists()

    def test_resumes_from_a_partial_file(self, tmp_path: Path) -> None:
        """Spec section 9: downloads are resumable.

        A 60 MB voice on a slow connection is exactly the download that gets
        interrupted, and starting from zero is what makes people give up.
        """
        partial = tmp_path / "f.bin.part"
        partial.write_bytes(PAYLOAD[:2000])
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers.get("Range", ""))
            return httpx.Response(
                206,
                content=PAYLOAD[2000:],
                headers={
                    "content-range": f"bytes 2000-{len(PAYLOAD) - 1}/{len(PAYLOAD)}"
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = download_file(
                "https://example.invalid/f",
                tmp_path / "f.bin",
                expected_bytes=len(PAYLOAD),
                client=client,
            )

        assert seen == ["bytes=2000-"]
        assert result.read_bytes() == PAYLOAD

    def test_restarts_when_the_server_ignores_the_range(self, tmp_path: Path) -> None:
        """Appending to a partial file after a 200 would duplicate the prefix.

        Some servers and proxies ignore Range silently. Detecting it by status
        code rather than trusting the request is the difference between a
        correct file and a corrupt one that still passes a length check.
        """
        partial = tmp_path / "f.bin.part"
        partial.write_bytes(PAYLOAD[:2000])

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PAYLOAD)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            result = download_file(
                "https://example.invalid/f",
                tmp_path / "f.bin",
                expected_bytes=len(PAYLOAD),
                client=client,
            )

        assert result.read_bytes() == PAYLOAD

    def test_a_short_response_is_an_error(self, tmp_path: Path) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PAYLOAD[:100])

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(DownloadError, match="expected"),
        ):
            download_file(
                "https://example.invalid/f",
                tmp_path / "f.bin",
                expected_bytes=len(PAYLOAD),
                client=client,
            )

    def test_an_http_error_is_reported_with_the_url(self, tmp_path: Path) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        with (
            httpx.Client(transport=httpx.MockTransport(handler)) as client,
            pytest.raises(DownloadError, match="404"),
        ):
            download_file(
                "https://example.invalid/f", tmp_path / "f.bin", client=client
            )

    def test_progress_reaches_the_total(self, tmp_path: Path) -> None:
        reports: list[Progress] = []

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PAYLOAD)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            download_file(
                "https://example.invalid/f",
                tmp_path / "f.bin",
                expected_bytes=len(PAYLOAD),
                on_progress=reports.append,
                client=client,
            )

        assert reports
        assert reports[-1].downloaded_bytes == len(PAYLOAD)
        assert reports[-1].fraction == 1.0


class TestProgressArithmetic:
    def test_eta_is_none_before_anything_transfers(self) -> None:
        # Spec section 9 asks for an *accurate* ETA. The honest answer to "how
        # long?" before the first byte is that it is unknown.
        progress = Progress(0, 1000, rate_bytes_per_second=0.0, resumed=False)
        assert progress.eta_seconds is None

    def test_eta_is_none_without_a_total(self) -> None:
        progress = Progress(500, None, rate_bytes_per_second=100.0, resumed=False)
        assert progress.eta_seconds is None
        assert progress.fraction is None

    def test_eta_divides_remaining_by_rate(self) -> None:
        progress = Progress(400, 1000, rate_bytes_per_second=100.0, resumed=False)
        assert progress.eta_seconds == pytest.approx(6.0)

    def test_fraction_never_exceeds_one(self) -> None:
        progress = Progress(1200, 1000, rate_bytes_per_second=1.0, resumed=False)
        assert progress.fraction == 1.0
