"""Model download, storage, and lifecycle. See ADR-010 and spec §4."""

from voxforge_core.models.cache import BlobStore, hash_file
from voxforge_core.models.catalog import CATALOG, ModelFile, ModelSpec, find_model
from voxforge_core.models.download import DownloadError, Progress, download_file
from voxforge_core.models.manager import (
    InstalledModel,
    ModelManager,
    ModelNotInstalledError,
)

__all__ = [
    "CATALOG",
    "BlobStore",
    "DownloadError",
    "InstalledModel",
    "ModelFile",
    "ModelManager",
    "ModelNotInstalledError",
    "ModelSpec",
    "Progress",
    "download_file",
    "find_model",
    "hash_file",
]
