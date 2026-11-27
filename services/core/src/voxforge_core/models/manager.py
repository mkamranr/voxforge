"""Installing, reference counting, and evicting models.

Spec section 4 requires reference counting and *safe* eviction. The safety is
the point: two voice profiles can name the same weights, and deleting one must
not pull the file out from under the other.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, select

from voxforge_core.db.base import session_scope
from voxforge_core.db.models import ModelInstall
from voxforge_core.models.cache import BlobStore, hash_file
from voxforge_core.models.catalog import ModelSpec
from voxforge_core.models.download import ProgressCallback, download_file

__all__ = ["InstalledModel", "ModelManager", "ModelNotInstalledError"]


class ModelNotInstalledError(LookupError):
    """A model was requested that is not on disk.

    Carries the key so the caller can name it in an error the user can act on,
    rather than reporting that "a model" is missing.
    """

    def __init__(self, engine_id: str, key: str) -> None:
        """Record which model was missing so the caller can name it."""
        super().__init__(f"model not installed: {engine_id}/{key}")
        self.engine_id = engine_id
        self.key = key


@dataclass(frozen=True, slots=True)
class InstalledModel:
    """A model present on disk and usable."""

    engine_id: str
    key: str
    #: Directory containing the files under the names the engine expects.
    directory: Path
    #: The weights file itself.
    primary_path: Path
    size_bytes: int
    license: str


class ModelManager:
    """Downloads models, tracks their use, and reclaims their space."""

    def __init__(self, models_root: Path, engine: Engine) -> None:
        """Manage models under ``models_root``, recording them via ``engine``."""
        self.root = models_root
        self.store = BlobStore(models_root)
        self.engine = engine

    # -- layout ---------------------------------------------------------------

    def install_dir(self, engine_id: str, key: str) -> Path:
        """Where an engine finds a model's files under their expected names.

        Engines load by filename -- Piper looks for ``<voice>.onnx.json`` beside
        ``<voice>.onnx`` -- so a content-addressed blob path is unusable
        directly. This directory links the blobs under the right names.
        """
        return self.root / "installed" / engine_id / key

    # -- installation ---------------------------------------------------------

    def is_installed(self, spec: ModelSpec) -> bool:
        """Whether every file this model needs is materialised on disk."""
        directory = self.install_dir(spec.engine_id, spec.key)
        return all((directory / file.filename).is_file() for file in spec.files)

    def install(
        self,
        spec: ModelSpec,
        *,
        on_progress: ProgressCallback | None = None,
        force: bool = False,
    ) -> InstalledModel:
        """Download and materialise a model. Idempotent unless ``force``."""
        if not force and self.is_installed(spec):
            return self._describe(spec)

        directory = self.install_dir(spec.engine_id, spec.key)
        directory.mkdir(parents=True, exist_ok=True)

        for file in spec.files:
            if not self.store.has(file.sha256):
                staging = self.root / "staging" / file.filename
                download_file(
                    file.url,
                    staging,
                    expected_bytes=file.size_bytes,
                    on_progress=on_progress,
                )
                # Verified against the catalog hash before it enters the store.
                # A corrupt download must never become a cache entry: the next
                # run would find it present and skip re-downloading forever.
                self.store.add(staging, expected_hash=file.sha256)

            self._link(self.store.open(file.sha256), directory / file.filename)

        self._record(spec)
        return self._describe(spec)

    def _link(self, blob: Path, target: Path) -> None:
        """Hard-link a blob into place, copying if the filesystem refuses.

        A hard link keeps one copy on disk when several models share a file.
        Windows and cross-device layouts may refuse, and a copy that costs disk
        beats an install that fails.
        """
        if target.exists():
            target.unlink()
        try:
            target.hardlink_to(blob)
        except OSError:
            target.write_bytes(blob.read_bytes())

    def _record(self, spec: ModelSpec) -> None:
        primary = spec.primary_file
        with session_scope(self.engine) as session:
            existing = session.scalar(
                select(ModelInstall).where(ModelInstall.content_hash == primary.sha256)
            )
            if existing is not None:
                existing.path = str(self.install_dir(spec.engine_id, spec.key))
                return

            session.add(
                ModelInstall(
                    engine_id=spec.engine_id,
                    model_key=spec.key,
                    content_hash=primary.sha256,
                    path=str(self.install_dir(spec.engine_id, spec.key)),
                    size_bytes=spec.total_bytes,
                    license=spec.license,
                    ref_count=0,
                )
            )

    def _describe(self, spec: ModelSpec) -> InstalledModel:
        directory = self.install_dir(spec.engine_id, spec.key)
        return InstalledModel(
            engine_id=spec.engine_id,
            key=spec.key,
            directory=directory,
            primary_path=directory / spec.primary_file.filename,
            size_bytes=spec.total_bytes,
            license=spec.license,
        )

    def require(self, spec: ModelSpec) -> InstalledModel:
        """Return an installed model, or raise with something actionable."""
        if not self.is_installed(spec):
            raise ModelNotInstalledError(spec.engine_id, spec.key)
        return self._describe(spec)

    # -- reference counting ---------------------------------------------------

    def acquire(self, spec: ModelSpec) -> None:
        """Claim a model. Eviction will not touch it while claimed."""
        self._adjust_refs(spec, +1)

    def release(self, spec: ModelSpec) -> None:
        """Give up a claim.

        Clamped at zero rather than allowed to go negative. A double release is
        a bug, but a negative count turns that bug into deleted weights another
        profile still needs -- the check constraint would reject the write, so
        clamping keeps the bug loud without being destructive.
        """
        self._adjust_refs(spec, -1)

    def _adjust_refs(self, spec: ModelSpec, delta: int) -> None:
        with session_scope(self.engine) as session:
            record = session.scalar(
                select(ModelInstall).where(
                    ModelInstall.content_hash == spec.primary_file.sha256
                )
            )
            if record is None:
                return
            record.ref_count = max(0, record.ref_count + delta)

    def ref_count(self, spec: ModelSpec) -> int:
        """How many holders currently claim this model."""
        with session_scope(self.engine) as session:
            record = session.scalar(
                select(ModelInstall).where(
                    ModelInstall.content_hash == spec.primary_file.sha256
                )
            )
            return 0 if record is None else record.ref_count

    # -- reclaiming space -----------------------------------------------------

    def uninstall(self, spec: ModelSpec, *, force: bool = False) -> bool:
        """Remove a model. Refuses while it is claimed, unless forced.

        Returns whether anything was removed.
        """
        if not force and self.ref_count(spec) > 0:
            return False

        directory = self.install_dir(spec.engine_id, spec.key)
        for file in spec.files:
            (directory / file.filename).unlink(missing_ok=True)
        # The whole directory, not only the files the catalog names: an engine
        # may derive files beside them -- Opus-MT converts its archive on first
        # load -- and an uninstall that left those behind would not remove
        # what it installed (spec section 9).
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)

        for file in spec.files:
            self.store.remove(file.sha256)

        with session_scope(self.engine) as session:
            record = session.scalar(
                select(ModelInstall).where(
                    ModelInstall.content_hash == spec.primary_file.sha256
                )
            )
            if record is not None:
                session.delete(record)

        return True

    def disk_usage(self) -> dict[str, int]:
        """Bytes on disk, per engine, plus a total.

        Spec section 9 requires the model cache to report usage per engine, so a
        user asking why the application is several gigabytes gets an answer
        broken down usefully rather than a single number.
        """
        usage: dict[str, int] = {}
        with session_scope(self.engine) as session:
            for record in session.scalars(select(ModelInstall)):
                usage[record.engine_id] = (
                    usage.get(record.engine_id, 0) + record.size_bytes
                )
        usage["_total"] = self.store.total_bytes()
        return usage

    def verify_all(self) -> dict[str, bool]:
        """Re-hash every recorded model. Slow, and worth it when audio is wrong."""
        results: dict[str, bool] = {}
        with session_scope(self.engine) as session:
            for record in session.scalars(select(ModelInstall)):
                path = self.store.path_for(record.content_hash)
                results[f"{record.engine_id}/{record.model_key}"] = (
                    path.is_file() and hash_file(path) == record.content_hash
                )
        return results
