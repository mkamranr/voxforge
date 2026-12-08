"""Forward migration of ``.voxproj`` contents (ADR-030).

One function per step, ``MIGRATIONS[n]`` taking a version-``n`` manifest and
project to version ``n + 1``. An import applies every step from the file's
version to :data:`FORMAT_VERSION`. A file newer than this app is refused with
the version it needs: guessing at a format from the future would import
something other than what was exported.

There are no steps yet; version 1 is the first. Each version's first export
is kept as a test fixture, and the tests open every one of them.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from voxforge_core.projects.format import FORMAT_VERSION

__all__ = ["MIGRATIONS", "NewerFormat", "migrate"]

Step = Callable[[dict[str, Any], dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]]

MIGRATIONS: dict[int, Step] = {}


class NewerFormat(ValueError):
    """The file was written by a newer VoxForge."""


def migrate(
    manifest: dict[str, Any], project: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bring ``manifest`` and ``project`` up to :data:`FORMAT_VERSION`."""
    version = manifest.get("format_version")
    if not isinstance(version, int) or version < 1:
        raise ValueError(f"format_version {version!r} is not a version")
    if version > FORMAT_VERSION:
        raise NewerFormat(
            f"this project is format {version}; this VoxForge reads up to "
            f"{FORMAT_VERSION}. Update VoxForge to open it."
        )
    while version < FORMAT_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:  # pragma: no cover - a gap in the chain is a bug
            raise RuntimeError(f"no migration from format {version}")
        manifest, project = step(manifest, project)
        version += 1
        manifest["format_version"] = version
    return manifest, project
