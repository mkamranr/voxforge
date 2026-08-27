"""Package version, read from installed metadata.

Kept in its own module for two reasons: it breaks the import cycle between
``voxforge_api`` and ``voxforge_api.app``, and it keeps ``pyproject.toml`` the
single source of truth for the version number.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("voxforge-api")
except PackageNotFoundError:  # pragma: no cover - only when running from source
    __version__ = "0.0.0+unknown"
