"""Model installation, reference counting, and the catalog.

Reference counting is the part worth testing hard: spec section 4 asks for
*safe* eviction, and the failure it prevents is deleting weights another voice
profile is still using.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import Engine

from voxforge_core.db import Base, create_database_engine
from voxforge_core.models.catalog import CATALOG, ModelFile, ModelSpec, find_model
from voxforge_core.models.manager import ModelManager, ModelNotInstalledError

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


class TestModelManager:
    def test_requiring_a_missing_model_names_it(
        self, tmp_path: Path, engine: Engine
    ) -> None:
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)

        with pytest.raises(ModelNotInstalledError) as caught:
            manager.require(spec)

        assert caught.value.key == "test-voice"
        assert "test-engine/test-voice" in str(caught.value)

    def test_reference_counting_protects_a_shared_model(
        self, tmp_path: Path, engine: Engine
    ) -> None:
        """Spec section 4's "safe eviction".

        Two profiles naming the same weights: deleting one must not pull the
        file out from under the other.
        """
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)

        manager.acquire(spec)
        manager.acquire(spec)
        assert manager.ref_count(spec) == 2

        assert manager.uninstall(spec) is False, "claimed model must not be removed"

        manager.release(spec)
        assert manager.uninstall(spec) is False, "still claimed once"

        manager.release(spec)
        assert manager.uninstall(spec) is True

    def test_release_does_not_go_negative(self, tmp_path: Path, engine: Engine) -> None:
        # A double release is a bug; a negative count turns that bug into
        # deleted weights another profile still needs.
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)

        manager.release(spec)
        manager.release(spec)

        assert manager.ref_count(spec) == 0

    def test_force_uninstall_overrides_the_count(
        self, tmp_path: Path, engine: Engine
    ) -> None:
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)
        manager.acquire(spec)

        assert manager.uninstall(spec, force=True) is True
        assert not manager.is_installed(spec)

    def test_uninstall_removes_files_an_engine_derived(
        self, tmp_path: Path, engine: Engine
    ) -> None:
        """Opus-MT converts beside its archive; the conversion goes with it."""
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)
        derived = manager.install_dir(spec.engine_id, spec.key) / "ct2-int8"
        derived.mkdir()
        (derived / "model.bin").write_bytes(b"converted")

        assert manager.uninstall(spec) is True
        assert not manager.install_dir(spec.engine_id, spec.key).exists()

    def test_disk_usage_breaks_down_by_engine(
        self, tmp_path: Path, engine: Engine
    ) -> None:
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)

        usage = manager.disk_usage()

        assert usage["test-engine"] == len(PAYLOAD)
        assert usage["_total"] == len(PAYLOAD)

    def test_verify_all_reports_per_model(self, tmp_path: Path, engine: Engine) -> None:
        manager = ModelManager(tmp_path / "models", engine)
        spec = fake_spec(tmp_path)
        _install_locally(manager, spec)

        assert manager.verify_all() == {"test-engine/test-voice": True}


def _install_locally(manager: ModelManager, spec: ModelSpec) -> None:
    """Put a model in place without touching the network."""
    staging = manager.root / "staging" / spec.primary_file.filename
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.write_bytes(PAYLOAD)
    manager.store.add(staging, expected_hash=spec.primary_file.sha256)

    directory = manager.install_dir(spec.engine_id, spec.key)
    directory.mkdir(parents=True, exist_ok=True)
    manager._link(
        manager.store.open(spec.primary_file.sha256),
        directory / spec.primary_file.filename,
    )
    manager._record(spec)


class TestCatalog:
    def test_every_entry_declares_a_licence(self) -> None:
        """Spec section 5: every model's licence is recorded, not inherited.

        Piper voices vary by training corpus, so the engine's GPL-3.0 says
        nothing about the weights.
        """
        for spec in CATALOG:
            assert spec.license.strip(), f"{spec.key} has no licence"

    def test_every_file_declares_a_hash_and_a_size(self) -> None:
        for spec in CATALOG:
            for file in spec.files:
                assert len(file.sha256) == 64, f"{spec.key}/{file.filename}"
                assert file.size_bytes > 0

    def test_every_url_is_https(self) -> None:
        # Plain HTTP for a file about to be executed by an inference runtime is
        # a supply-chain problem, hash or no hash.
        for spec in CATALOG:
            for file in spec.files:
                assert file.url.startswith("https://"), file.url

    def test_keys_are_unique_per_engine(self) -> None:
        seen = {(spec.engine_id, spec.key) for spec in CATALOG}
        assert len(seen) == len(CATALOG)

    def test_lookup_finds_a_known_model_and_rejects_others(self) -> None:
        assert find_model("piper", "en_US-lessac-medium") is not None
        assert find_model("piper", "nope") is None
        assert find_model("nope", "en_US-lessac-medium") is None

    def test_translation_models_are_keyed_by_direction(self) -> None:
        """A dub asks for ``<source>-<target>``; the key must be exactly that."""
        for spec in (s for s in CATALOG if s.engine_id == "opusmt"):
            source, target = spec.key.split("-")
            assert spec.languages == (source, target)

    def test_translation_models_come_from_helsinki_nlp_itself(self) -> None:
        """ADR-019: the original release, not a re-upload with its own metadata."""
        for spec in (s for s in CATALOG if s.engine_id == "opusmt"):
            assert len(spec.files) == 1
            assert spec.primary_file.url.startswith(
                f"https://object.pouta.csc.fi/OPUS-MT-models/{spec.key}/"
            )
            assert spec.primary_file.filename.endswith(".zip")
