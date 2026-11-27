"""Finding ffmpeg, and failing usefully when it is absent.

ADR-021 puts the binary in the api image and names its directory in
``VOXFORGE_FFMPEG_DIR``. A host test run may have one on ``PATH`` instead, and
the pipeline should use it -- but the configured directory wins, because that
is the one whose version is known.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from voxforge_core.media.tools import (
    FfmpegUnavailable,
    binary_names,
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


class TestLocateFromDirectory:
    def test_finds_both_binaries(self, tmp_path: Path) -> None:
        _executable(tmp_path / "ffmpeg")
        _executable(tmp_path / "ffprobe")

        tools = locate_tools(tmp_path, _no_path, "linux-x86_64")

        assert tools.ffmpeg == tmp_path / "ffmpeg"
        assert tools.ffprobe == tmp_path / "ffprobe"

    def test_is_preferred_over_one_on_path(self, tmp_path: Path) -> None:
        """The image's build has a known version; whatever is on PATH does not."""
        _executable(tmp_path / "ffmpeg")
        _executable(tmp_path / "ffprobe")

        tools = locate_tools(tmp_path, lambda name: f"/usr/bin/{name}", "linux-x86_64")

        assert tools.ffmpeg == tmp_path / "ffmpeg"

    def test_one_binary_falls_through_rather_than_half_working(
        self, tmp_path: Path
    ) -> None:
        """Fall through rather than half-work.

        A directory with one binary would fail three stages later on the other,
        which is the failure this avoids.
        """
        _executable(tmp_path / "ffmpeg")

        tools = locate_tools(tmp_path, lambda name: f"/usr/bin/{name}", "linux-x86_64")

        assert tools.ffmpeg == Path("/usr/bin/ffmpeg")

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
    def test_a_non_executable_file_does_not_count(self, tmp_path: Path) -> None:
        """Require the executable bit.

        Archives extract without it more often than anyone expects, and the
        resulting error names the wrong problem.
        """
        (tmp_path / "ffmpeg").write_text("not executable")
        (tmp_path / "ffprobe").write_text("not executable")

        with pytest.raises(FfmpegUnavailable):
            locate_tools(tmp_path, _no_path, "linux-x86_64")

    def test_uses_the_platform_s_file_names(self, tmp_path: Path) -> None:
        _executable(tmp_path / "ffmpeg.exe")
        _executable(tmp_path / "ffprobe.exe")

        tools = locate_tools(tmp_path, _no_path, "windows-x86_64")

        assert tools.ffmpeg.name == "ffmpeg.exe"


class TestLocateFromPath:
    def test_is_used_when_no_directory_is_configured(self) -> None:
        tools = locate_tools(
            None, lambda name: f"/usr/local/bin/{name}", "darwin-arm64"
        )
        assert tools.ffmpeg == Path("/usr/local/bin/ffmpeg")
        assert tools.ffprobe == Path("/usr/local/bin/ffprobe")

    def test_is_used_when_the_directory_is_empty(self, tmp_path: Path) -> None:
        tools = locate_tools(tmp_path, lambda name: f"/usr/bin/{name}", "linux-x86_64")
        assert tools.ffmpeg == Path("/usr/bin/ffmpeg")

    def test_needs_both_to_count(self) -> None:
        def only_ffmpeg(name: str) -> str | None:
            return "/usr/bin/ffmpeg" if name == "ffmpeg" else None

        with pytest.raises(FfmpegUnavailable):
            locate_tools(None, only_ffmpeg, "linux-x86_64")


class TestWhenAbsent:
    def test_raises_rather_than_returning_a_broken_handle(self) -> None:
        with pytest.raises(FfmpegUnavailable):
            locate_tools(None, _no_path, "linux-x86_64")

    def test_the_message_says_what_is_missing(self) -> None:
        with pytest.raises(FfmpegUnavailable, match="ffprobe"):
            locate_tools(None, _no_path, "linux-x86_64")

    def test_the_message_says_where_it_looked(self, tmp_path: Path) -> None:
        """Name the directory that was searched.

        An error naming only the tool sends the user hunting; naming the
        directory tells them what to fix.
        """
        with pytest.raises(FfmpegUnavailable) as caught:
            locate_tools(tmp_path, _no_path, "linux-x86_64")
        assert str(tmp_path) in str(caught.value)
        assert "PATH" in str(caught.value)

    def test_the_message_names_the_variable_that_fixes_it(self) -> None:
        with pytest.raises(FfmpegUnavailable, match="VOXFORGE_FFMPEG_DIR"):
            locate_tools(None, _no_path, "linux-x86_64")
