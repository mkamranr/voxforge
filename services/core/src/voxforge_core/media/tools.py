"""Where ffmpeg is, and what to say when it is nowhere.

ADR-020 fetches a pinned build into the model cache. This module finds it, and
accepts one on ``PATH`` as a development convenience -- but only second, since
a cached binary's version is known and an arbitrary one is not.

The failure here is as much a feature as the success. Stage 1 of the dub job
calls this before any expensive stage runs, so an absent binary is reported in
the first second rather than at the mux, and the message names the directory
that would fix it.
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
    "cached_tools_dir",
    "locate_tools",
]

#: Subdirectory of the model cache that holds fetched binaries.
CACHE_SUBDIR = "ffmpeg"

#: Injected so the search can be tested without depending on the host's PATH.
PathLookup = Callable[[str], str | None]


class FfmpegUnavailable(RuntimeError):
    """Neither the cache nor ``PATH`` has a usable ffmpeg and ffprobe."""


def binary_names(platform_tag: str) -> tuple[str, str]:
    """The ``(ffmpeg, ffprobe)`` filenames for ``platform_tag``."""
    suffix = ".exe" if platform_tag.startswith("windows") else ""
    return f"ffmpeg{suffix}", f"ffprobe{suffix}"


def cached_tools_dir(cache_root: Path, platform_tag: str) -> Path:
    """Where a fetched build for ``platform_tag`` lives under ``cache_root``.

    The platform is a path component rather than an assumption: a cache
    directory can be copied between machines, and a silently wrong binary is
    worse than a missing one.
    """
    return cache_root / CACHE_SUBDIR / platform_tag


def _usable(path: Path) -> bool:
    """Whether ``path`` is a file this process could actually execute."""
    return path.is_file() and os.access(path, os.X_OK)


def _from_cache(cache_root: Path, platform_tag: str) -> FfmpegTools | None:
    directory = cached_tools_dir(cache_root, platform_tag)
    ffmpeg_name, ffprobe_name = binary_names(platform_tag)
    ffmpeg, ffprobe = directory / ffmpeg_name, directory / ffprobe_name
    if _usable(ffmpeg) and _usable(ffprobe):
        return FfmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe)
    # Deliberately all-or-nothing. A half-extracted cache that yielded one
    # binary would fail at whichever stage first needed the other, which is
    # both later and harder to read than failing here.
    return None


def _from_path(which: PathLookup, platform_tag: str) -> FfmpegTools | None:
    ffmpeg_name, ffprobe_name = binary_names(platform_tag)
    ffmpeg, ffprobe = which(ffmpeg_name), which(ffprobe_name)
    if ffmpeg and ffprobe:
        return FfmpegTools(ffmpeg=Path(ffmpeg), ffprobe=Path(ffprobe))
    return None


def locate_tools(
    cache_root: Path,
    which: PathLookup = shutil.which,
    platform_tag: str | None = None,
) -> FfmpegTools:
    """Find ffmpeg and ffprobe, cache first, then ``PATH``.

    Raises :class:`FfmpegUnavailable` naming both binaries and the directory
    that was searched, so the message is something a user can act on rather
    than a statement that something is missing.
    """
    tag = platform_tag if platform_tag is not None else current_platform_tag()

    found = _from_cache(cache_root, tag) or _from_path(which, tag)
    if found is not None:
        return found

    ffmpeg_name, ffprobe_name = binary_names(tag)
    raise FfmpegUnavailable(
        f"{ffmpeg_name} and {ffprobe_name} were not found. Looked in "
        f"{cached_tools_dir(cache_root, tag)} and on PATH. Install them from "
        f"Settings, which fetches a pinned build for {tag}.",
    )
