"""Stage 9's ffmpeg call: one mix, one encode, the picture copied."""

from __future__ import annotations

import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from voxforge_core.media.ffmpeg import (
    CommandResult,
    FfmpegFailed,
    FfmpegStopped,
    FfmpegTools,
    mux_command,
    run_stoppable,
)
from voxforge_core.media.service import MediaService

TOOLS = FfmpegTools(ffmpeg=Path("/opt/ffmpeg"), ffprobe=Path("/opt/ffprobe"))
SOURCE = Path("/media/clip.mp4")
VOICE = Path("/scratch/voice.wav")
BED = Path("/scratch/bed.wav")
OUT = Path("/data/exports/d1/clip.de.mp4")


def _after(command: list[str], flag: str) -> list[str]:
    return [command[i + 1] for i, part in enumerate(command) if part == flag]


class TestMuxCommand:
    def test_copies_the_picture_and_encodes_aac_once(self) -> None:
        command = mux_command(SOURCE, VOICE, OUT, TOOLS, has_video=True)
        assert _after(command, "-c:v") == ["copy"]
        assert _after(command, "-c:a") == ["aac"]
        assert "0:v:0" in _after(command, "-map")

    def test_without_a_bed_the_voice_is_the_only_audio(self) -> None:
        command = mux_command(SOURCE, VOICE, OUT, TOOLS, has_video=True)
        assert "1:a:0" in _after(command, "-map")
        assert "-filter_complex" not in command
        assert "0:a" not in " ".join(_after(command, "-map"))

    def test_with_a_bed_mixes_it_under_at_its_level_without_halving(self) -> None:
        command = mux_command(
            SOURCE, VOICE, OUT, TOOLS, has_video=True, bed=BED, bed_level=0.5
        )
        graph = _after(command, "-filter_complex")[0]
        assert "volume=0.5000" in graph
        assert "amix=inputs=2" in graph
        assert "normalize=0" in graph
        assert _after(command, "-map")[0] == "[mix]"
        assert _after(command, "-i") == [str(SOURCE), str(VOICE), str(BED)]

    def test_audio_only_maps_no_video(self) -> None:
        command = mux_command(
            SOURCE, VOICE, Path("/out/clip.de.m4a"), TOOLS, has_video=False
        )
        assert "-c:v" not in command
        assert "0:v:0" not in _after(command, "-map")

    @pytest.mark.parametrize(
        ("name", "faststart"), [("a.mp4", True), ("a.m4a", True), ("a.mkv", False)]
    )
    def test_mp4_family_puts_the_index_first(self, name: str, faststart: bool) -> None:
        command = mux_command(SOURCE, VOICE, Path(name), TOOLS, has_video=True)
        assert ("+faststart" in command) is faststart

    def test_never_reads_stdin_and_ends_with_the_destination(self) -> None:
        command = mux_command(SOURCE, VOICE, OUT, TOOLS, has_video=True)
        assert "-nostdin" in command
        assert command[-1] == str(OUT)

    @pytest.mark.parametrize("level", [-0.1, 1.5])
    def test_a_bed_level_outside_the_mix_is_refused(self, level: float) -> None:
        with pytest.raises(ValueError, match="bed_level"):
            mux_command(
                SOURCE, VOICE, OUT, TOOLS, has_video=True, bed=BED, bed_level=level
            )


def _tools_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir()
    for name in ("ffmpeg", "ffprobe", "ffmpeg.exe", "ffprobe.exe"):
        binary = directory / name
        binary.write_bytes(b"")
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    return directory


class TestMuxService:
    def test_the_partial_keeps_the_extension_ffmpeg_picks_a_container_by(
        self, tmp_path: Path
    ) -> None:
        seen: list[str] = []

        def runner(command: list[str]) -> CommandResult:
            seen.append(command[-1])
            Path(command[-1]).write_bytes(b"ftyp")
            return CommandResult(0, "", "")

        destination = tmp_path / "exports" / "clip.de.mp4"
        MediaService(_tools_dir(tmp_path), runner).mux(
            SOURCE, VOICE, destination, has_video=True
        )

        assert seen[0].endswith(".mp4")
        assert Path(seen[0]) != destination
        assert list(destination.parent.iterdir()) == [destination]

    def test_a_failure_leaves_no_export(self, tmp_path: Path) -> None:
        def runner(command: list[str]) -> CommandResult:
            Path(command[-1]).write_bytes(b"ft")
            return CommandResult(1, "", "Could not find tag for codec")

        destination = tmp_path / "exports" / "clip.de.mp4"
        with pytest.raises(FfmpegFailed, match="Could not find tag"):
            MediaService(_tools_dir(tmp_path), runner).mux(
                SOURCE, VOICE, destination, has_video=True
            )
        assert list(destination.parent.iterdir()) == []


class TestStoppableMux:
    def test_a_stopped_mux_leaves_no_export(self, tmp_path: Path) -> None:
        def stoppable(
            command: list[str], should_stop: Callable[[], bool]
        ) -> CommandResult:
            Path(command[-1]).write_bytes(b"ft")
            assert should_stop()
            raise FfmpegStopped("ffmpeg was stopped")

        destination = tmp_path / "exports" / "clip.de.mp4"
        service = MediaService(_tools_dir(tmp_path), stoppable=stoppable)
        with pytest.raises(FfmpegStopped):
            service.mux(
                SOURCE, VOICE, destination, has_video=True, should_stop=lambda: True
            )
        assert list(destination.parent.iterdir()) == []

    def test_without_should_stop_the_plain_runner_is_used(self, tmp_path: Path) -> None:
        used: list[str] = []

        def runner(command: list[str]) -> CommandResult:
            used.append("plain")
            Path(command[-1]).write_bytes(b"ftyp")
            return CommandResult(0, "", "")

        MediaService(_tools_dir(tmp_path), runner).mux(
            SOURCE, VOICE, tmp_path / "out.mp4", has_video=True
        )
        assert used == ["plain"]


class TestRunStoppable:
    def test_a_finished_tool_returns_its_output(self) -> None:
        result = run_stoppable(
            [
                sys.executable,
                "-c",
                "import sys; print('out'); print('err', file=sys.stderr)",
            ],
            lambda: False,
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "out"
        assert result.stderr.strip() == "err"

    def test_a_running_tool_is_killed_when_asked(self) -> None:
        started = time.monotonic()
        with pytest.raises(FfmpegStopped):
            run_stoppable(
                [sys.executable, "-c", "import time; time.sleep(30)"], lambda: True
            )
        assert time.monotonic() - started < 10
