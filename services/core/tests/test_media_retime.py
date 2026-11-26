"""Stage 8's ffmpeg call: speed a line up without changing its pitch.

The command line is tested rather than the binary, as in test_media_ffmpeg.
The service test covers the one property a command line cannot show: a
failed or interrupted write never leaves a file a resumed stage would trust.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from voxforge_core.media.ffmpeg import (
    DUB_SAMPLE_RATE_HZ,
    CommandResult,
    FfmpegFailed,
    FfmpegTools,
    retime_command,
)
from voxforge_core.media.service import MediaService

TOOLS = FfmpegTools(ffmpeg=Path("/opt/ffmpeg"), ffprobe=Path("/opt/ffprobe"))
SOURCE = Path("/scratch/line.wav")
DEST = Path("/scratch/line-fit.wav")


def _after(command: list[str], flag: str) -> str:
    return command[command.index(flag) + 1]


class TestRetimeCommand:
    def test_speeds_up_with_atempo_which_keeps_the_pitch(self) -> None:
        command = retime_command(SOURCE, DEST, TOOLS, 1.1)
        assert _after(command, "-filter:a") == "atempo=1.100000"

    def test_a_line_that_already_fits_is_only_resampled(self) -> None:
        command = retime_command(SOURCE, DEST, TOOLS, 1.0)
        assert "-filter:a" not in command
        assert _after(command, "-ar") == str(DUB_SAMPLE_RATE_HZ)

    def test_writes_mono_at_the_dub_rate(self) -> None:
        command = retime_command(SOURCE, DEST, TOOLS, 1.05)
        assert _after(command, "-ac") == "1"
        assert _after(command, "-ar") == "44100"

    def test_never_reads_stdin_and_overwrites(self) -> None:
        command = retime_command(SOURCE, DEST, TOOLS, 1.05)
        assert "-nostdin" in command
        assert "-y" in command

    def test_the_destination_is_the_last_argument(self) -> None:
        assert retime_command(SOURCE, DEST, TOOLS, 1.05)[-1] == str(DEST)

    @pytest.mark.parametrize("speed", [0.0, 0.4, 101.0])
    def test_a_speed_atempo_cannot_take_is_a_bug_not_a_chain(
        self, speed: float
    ) -> None:
        with pytest.raises(ValueError, match="outside atempo's range"):
            retime_command(SOURCE, DEST, TOOLS, speed)


def _tools_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir()
    for name in ("ffmpeg", "ffprobe", "ffmpeg.exe", "ffprobe.exe"):
        binary = directory / name
        binary.write_bytes(b"")
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    return directory


class TestRetimeService:
    def test_the_output_is_renamed_into_place_only_on_success(
        self, tmp_path: Path
    ) -> None:
        seen: list[list[str]] = []

        def runner(command: list[str]) -> CommandResult:
            seen.append(command)
            Path(command[-1]).write_bytes(b"RIFF")
            return CommandResult(0, "", "")

        destination = tmp_path / "fit" / "line.wav"
        MediaService(_tools_dir(tmp_path), runner).retime(
            tmp_path / "line.wav", destination, speed=1.1
        )

        assert destination.read_bytes() == b"RIFF"
        assert Path(seen[0][-1]) != destination, "ffmpeg writes a sibling"
        assert list(destination.parent.iterdir()) == [destination]

    def test_a_failure_leaves_nothing_behind(self, tmp_path: Path) -> None:
        def runner(command: list[str]) -> CommandResult:
            Path(command[-1]).write_bytes(b"RI")
            return CommandResult(1, "", "Invalid data")

        destination = tmp_path / "fit" / "line.wav"
        with pytest.raises(FfmpegFailed, match="Invalid data"):
            MediaService(_tools_dir(tmp_path), runner).retime(
                tmp_path / "line.wav", destination, speed=1.1
            )

        assert list(destination.parent.iterdir()) == []
