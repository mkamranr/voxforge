"""Content-addressed blob store for model weights.

Spec section 4 asks for "a shared, content-addressed model cache with reference
counting, disk-usage reporting, and safe eviction". This is the storage half;
reference counting and eviction live in ``manager``.

Addressing by content rather than by name means two models that happen to share
a file store it once, a partially written download can never be mistaken for a
complete one, and re-downloading an unchanged file is a no-op that costs a hash
rather than a transfer.
"""

from __future__ import annotations

import hashlib
import shutil
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

__all__ = ["BlobStore", "hash_file"]

#: 1 MiB. Large enough that syscall overhead is irrelevant, small enough that
#: hashing a 60 MB model does not hold 60 MB of buffers.
_CHUNK = 1024 * 1024


def hash_file(path: Path) -> str:
    """SHA-256 of a file, streamed."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class BlobStore:
    """Files addressed by the SHA-256 of their contents."""

    def __init__(self, root: Path) -> None:
        """Create a store rooted at ``root``. The directory is made on demand."""
        self.root = root

    @property
    def blobs_dir(self) -> Path:
        """Directory holding the content-addressed files."""
        return self.root / "blobs"

    def path_for(self, content_hash: str) -> Path:
        """Where a blob lives.

        Sharded on the first two hex characters. A single directory holding
        thousands of entries is slow to list on several filesystems, and this
        costs one line to avoid.
        """
        return self.blobs_dir / content_hash[:2] / content_hash

    def has(self, content_hash: str) -> bool:
        """Whether this content is already stored."""
        return self.path_for(content_hash).is_file()

    def add(self, source: Path, *, expected_hash: str | None = None) -> str:
        """Move a file into the store, returning its content hash.

        Verifies before storing when an expected hash is supplied. A mismatch
        raises and leaves the store untouched -- a corrupt or substituted
        download must never become a cache entry, because the next run would
        find it present and skip the download entirely.
        """
        actual = hash_file(source)
        if expected_hash is not None and actual != expected_hash:
            raise ValueError(
                f"content hash mismatch: expected {expected_hash}, got {actual}"
            )

        destination = self.path_for(actual)
        if destination.is_file():
            # Already stored. The source is redundant by definition, since its
            # contents are identical.
            source.unlink(missing_ok=True)
            return actual

        destination.parent.mkdir(parents=True, exist_ok=True)
        # Replace is atomic within a filesystem; the fallback covers a source
        # on a different device, which replace refuses.
        try:
            source.replace(destination)
        except OSError:
            shutil.move(str(source), str(destination))

        return actual

    def open(self, content_hash: str) -> Path:
        """Path to a stored blob.

        Raises rather than returning a path that does not exist, so a missing
        blob fails here rather than inside an inference runtime.
        """
        path = self.path_for(content_hash)
        if not path.is_file():
            raise FileNotFoundError(f"blob not in store: {content_hash}")
        return path

    def remove(self, content_hash: str) -> bool:
        """Delete a blob. Returns whether it was there."""
        path = self.path_for(content_hash)
        if not path.is_file():
            return False
        path.unlink()
        # Tidy the shard directory if it is now empty; leaving 256 empty
        # directories behind makes an uninstall look incomplete.
        with suppress(OSError):
            path.parent.rmdir()
        return True

    def iter_blobs(self) -> Iterator[tuple[str, int]]:
        """Every stored blob, as (hash, size)."""
        if not self.blobs_dir.is_dir():
            return
        for shard in sorted(self.blobs_dir.iterdir()):
            if not shard.is_dir():
                continue
            for blob in sorted(shard.iterdir()):
                if blob.is_file():
                    yield blob.name, blob.stat().st_size

    def total_bytes(self) -> int:
        """Disk used by the store. Spec section 9 requires reporting this."""
        return sum(size for _, size in self.iter_blobs())

    def verify(self, content_hash: str) -> bool:
        """Re-hash a stored blob and compare.

        Bit rot and truncated writes are rare; a model that produces garbage
        audio because of one is very hard to diagnose from the symptom.
        """
        path = self.path_for(content_hash)
        return path.is_file() and hash_file(path) == content_hash
