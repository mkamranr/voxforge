"""Finding ffmpeg, and failing usefully when it is absent.

ADR-020 puts the binary in the model cache. A development machine may have one
on ``PATH`` instead, and the pipeline should use it rather than insisting on a
download -- but the cache wins, because that is the one whose version is known.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from voxforge_core.media.tools import (
    FfmpegUnavailable,
    binary_names,
    cached_tools_dir,
    locate_tools,
)


def _executable(path: Path) -> Path:
    """A file that looks like a runnable binary."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def _no_path(_name: str) -> str | None:
    """A PATH lookup that finds nothing."""
    return None


class TestBinaryNames:
    def test_are_bare_on_unix(self) -> None:
        assert binary_names("darwin-arm64") == ("ffmpeg", "ffprobe")
        assert binary_names("linux-x86_64") == ("ffmpeg", "ffprobe")

    def test_carry_an_exe_suffix_on_windows(self) -> None:
        assert binary_names("windows-x86_64") == ("ffmpeg.exe", "ffprobe.exe")


class TestCachedToolsDir:
    def test_is_scoped_by_platform(self) -> None:
        """Scope the directory by platform.

        One cache can hold binaries for the machine that filled it and no
        other, so the platform is in the path rather than assumed.
        """
        directory = cached_tools_dir(Path("/cache"), "linux-aarch64")
        assert directory == Path("/cache/ffmpeg/linux-aarch64")


class TestLocateFromCache:
    def test_finds_both_binaries(self, tmp_path: Path) -> None:
        tools_dir = cached_tools_dir(tmp_path, "linux-x86_64")
        _executable(tools_dir / "ffmpeg")
        _executable(tools_dir / "ffprobe")

        tools = locate_tools(tmp_path, _no_path, "linux-x86_64")

        assert tools.ffmpeg == tools_dir / "ffmpeg"
        assert tools.ffprobe == tools_dir / "ffprobe"

    def test_is_preferred_over_one_on_path(self, tmp_path: Path) -> None:
        """The cached one has a known version; whatever is on PATH does not."""
        tools_dir = cached_tools_dir(tmp_path, "linux-x86_64")
        _executable(tools_dir / "ffmpeg")
        _executable(tools_dir / "ffprobe")

        tools = locate_tools(tmp_path, lambda name: f"/usr/bin/{name}", "linux-x86_64")

        assert tools.ffmpeg == tools_dir / "ffmpeg"

    def test_a_half_installed_cache_falls_through_rather_than_half_working(
        self, tmp_path: Path
    ) -> None:
        """Fall through rather than half-work.

        An interrupted extract leaves one binary. Using it and discovering the
        other is missing three stages later is the failure this avoids.
        """
        _executable(cached_tools_dir(tmp_path, "linux-x86_64") / "ffmpeg")

        tools = locate_tools(tmp_path, lambda name: f"/usr/bin/{name}", "linux-x86_64")

        assert tools.ffmpeg == Path("/usr/bin/ffmpeg")

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
    def test_a_non_executable_file_does_not_count(self, tmp_path: Path) -> None:
        """Require the executable bit.

        Archives extract without it more often than anyone expects, and the
        resulting error names the wrong problem.
        """
        tools_dir = cached_tools_dir(tmp_path, "linux-x86_64")
        tools_dir.mkdir(parents=True)
        (tools_dir / "ffmpeg").write_text("not executable")
        (tools_dir / "ffprobe").write_text("not executable")

        with pytest.raises(FfmpegUnavailable):
            locate_tools(tmp_path, _no_path, "linux-x86_64")


class TestLocateFromPath:
    def test_is_used_when_the_cache_is_empty(self, tmp_path: Path) -> None:
        tools = locate_tools(
            tmp_path, lambda name: f"/usr/local/bin/{name}", "darwin-arm64"
        )
        assert tools.ffmpeg == Path("/usr/local/bin/ffmpeg")
        assert tools.ffprobe == Path("/usr/local/bin/ffprobe")

    def test_needs_both_to_count(self, tmp_path: Path) -> None:
        def only_ffmpeg(name: str) -> str | None:
            return "/usr/bin/ffmpeg" if name == "ffmpeg" else None

        with pytest.raises(FfmpegUnavailable):
            locate_tools(tmp_path, only_ffmpeg, "linux-x86_64")


class TestWhenAbsent:
    def test_raises_rather_than_returning_a_broken_handle(self, tmp_path: Path) -> None:
        with pytest.raises(FfmpegUnavailable):
            locate_tools(tmp_path, _no_path, "linux-x86_64")

    def test_the_message_says_what_is_missing(self, tmp_path: Path) -> None:
        with pytest.raises(FfmpegUnavailable, match="ffmpeg"):
            locate_tools(tmp_path, _no_path, "linux-x86_64")

    def test_the_message_says_where_it_looked(self, tmp_path: Path) -> None:
        """Name the directory that was searched.

        An error naming only the tool sends the user hunting; naming the
        directory tells them what to fix.
        """
        with pytest.raises(FfmpegUnavailable) as caught:
            locate_tools(tmp_path, _no_path, "linux-x86_64")
        assert str(cached_tools_dir(tmp_path, "linux-x86_64")) in str(caught.value)
