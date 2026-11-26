"""Where ffmpeg is, and what to say when it is nowhere.

The api image carries a pinned, hash-verified LGPL build and points
``VOXFORGE_FFMPEG_DIR`` at it (ADR-021, amended for ADR-018). This module looks
there first and on ``PATH`` second. ``PATH`` is for host test runs only, and it
comes second because the image's binary has a known version and an arbitrary
one does not.

The failure here is as much a feature as the success. Stage 1 of the dub job
calls this before any expensive stage runs, so an absent binary is reported in
the first second rather than at the mux, and the message names what was
searched.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

from voxforge_core.engines.manifest import current_platform_tag
from voxforge_core.media.ffmpeg import FfmpegTools

__all__ = [
    "FfmpegUnavailable",
    "PathLookup",
    "binary_names",
    "locate_tools",
]

#: Injected so the search can be tested without depending on the host's PATH.
PathLookup = Callable[[str], str | None]


class FfmpegUnavailable(RuntimeError):
    """Neither the configured directory nor ``PATH`` has ffmpeg and ffprobe."""


def binary_names(platform_tag: str) -> tuple[str, str]:
    """The ``(ffmpeg, ffprobe)`` filenames for ``platform_tag``."""
    suffix = ".exe" if platform_tag.startswith("windows") else ""
    return f"ffmpeg{suffix}", f"ffprobe{suffix}"


def _usable(path: Path) -> bool:
    """Whether ``path`` is a file this process could actually execute."""
    return path.is_file() and os.access(path, os.X_OK)


def _from_dir(directory: Path, platform_tag: str) -> FfmpegTools | None:
    ffmpeg_name, ffprobe_name = binary_names(platform_tag)
    ffmpeg, ffprobe = directory / ffmpeg_name, directory / ffprobe_name
    if _usable(ffmpeg) and _usable(ffprobe):
        return FfmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe)
    # Deliberately all-or-nothing. A directory that yielded one binary would
    # fail at whichever stage first needed the other, which is both later and
    # harder to read than failing here.
    return None


def _from_path(which: PathLookup, platform_tag: str) -> FfmpegTools | None:
    ffmpeg_name, ffprobe_name = binary_names(platform_tag)
    ffmpeg, ffprobe = which(ffmpeg_name), which(ffprobe_name)
    if ffmpeg and ffprobe:
        return FfmpegTools(ffmpeg=Path(ffmpeg), ffprobe=Path(ffprobe))
    return None


def locate_tools(
    tools_dir: Path | None,
    which: PathLookup = shutil.which,
    platform_tag: str | None = None,
) -> FfmpegTools:
    """Find ffmpeg and ffprobe: ``tools_dir`` first, then ``PATH``.

    Raises :class:`FfmpegUnavailable` naming both binaries and everywhere that
    was searched, so the message is something a user can act on rather than a
    statement that something is missing.
    """
    tag = platform_tag if platform_tag is not None else current_platform_tag()

    found = (
        _from_dir(tools_dir, tag) if tools_dir is not None else None
    ) or _from_path(which, tag)
    if found is not None:
        return found

    ffmpeg_name, ffprobe_name = binary_names(tag)
    searched = f"{tools_dir} and on PATH" if tools_dir is not None else "on PATH"
    raise FfmpegUnavailable(
        f"{ffmpeg_name} and {ffprobe_name} were not found. Looked in {searched}. "
        "The api image ships both, so in a container this means the image was "
        "built without its ffmpeg stage; on a host, install them or set "
        "VOXFORGE_FFMPEG_DIR.",
    )
