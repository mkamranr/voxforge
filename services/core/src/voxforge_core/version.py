"""Package version, read from installed metadata.

Keeps ``pyproject.toml`` the single source of truth for the version number.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("voxforge-core")
except PackageNotFoundError:  # pragma: no cover - only when running from source
    __version__ = "0.0.0+unknown"
