"""Building and running ffmpeg and ffprobe command lines.

The command lines are tested rather than the binary. Two of the flags here are
load-bearing in ways that only show up in production -- ``-y`` and
``-nostdin`` -- and both would be invisible in a test that only asserted the
output file appeared.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from voxforge_core.media.ffmpeg import (
    CommandResult,
    FfmpegFailed,
    FfmpegTools,
    demux_command,
    probe_command,
    run_probe,
)
from voxforge_core.media.probe import UnsupportedMedia

TOOLS = FfmpegTools(ffmpeg=Path("/opt/ffmpeg"), ffprobe=Path("/opt/ffprobe"))
SOURCE = Path("/videos/clip.mp4")
DEST = Path("/scratch/out.wav")


def _probe_payload() -> dict[str, Any]:
    return {
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264"},
            {
                "index": 1,
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
            },
        ],
        "format": {"duration": "600.0"},
    }


def _runner(*, stdout: str = "", stderr: str = "", returncode: int = 0) -> Any:
    """A recording stand-in for the subprocess call."""
    calls: list[list[str]] = []

    def run(command: list[str]) -> CommandResult:
        calls.append(list(command))
        return CommandResult(returncode=returncode, stdout=stdout, stderr=stderr)

    run.calls = calls  # type: ignore[attr-defined]
    return run


class TestProbeCommand:
    def test_asks_for_json_on_stdout(self) -> None:
        command = probe_command(SOURCE, TOOLS)
        assert "-print_format" in command
        assert command[command.index("-print_format") + 1] == "json"

    def test_asks_for_streams_and_format(self) -> None:
        command = probe_command(SOURCE, TOOLS)
        assert "-show_streams" in command
        assert "-show_format" in command

    def test_runs_the_configured_ffprobe(self) -> None:
        assert probe_command(SOURCE, TOOLS)[0] == str(TOOLS.ffprobe)

    def test_the_source_is_the_last_argument(self) -> None:
        assert probe_command(SOURCE, TOOLS)[-1] == str(SOURCE)

    def test_a_path_with_spaces_stays_one_argument(self) -> None:
        """Keep the path intact.

        No shell is involved, so quoting would corrupt the path rather than
        protect it.
        """
        spaced = Path("/videos/my holiday film.mp4")
        assert probe_command(spaced, TOOLS)[-1] == str(spaced)
        assert "my holiday film.mp4" in probe_command(spaced, TOOLS)[-1]


class TestDemuxCommand:
    def test_defaults_to_sixteen_kilohertz_mono(self) -> None:
        """What the M3 ASR engine wants. Resampling later would be a second pass."""
        command = demux_command(SOURCE, DEST, TOOLS)
        assert command[command.index("-ar") + 1] == "16000"
        assert command[command.index("-ac") + 1] == "1"

    def test_the_rate_and_channels_are_configurable(self) -> None:
        command = demux_command(SOURCE, DEST, TOOLS, sample_rate_hz=44100, channels=2)
        assert command[command.index("-ar") + 1] == "44100"
        assert command[command.index("-ac") + 1] == "2"

    def test_drops_the_video_stream(self) -> None:
        assert "-vn" in demux_command(SOURCE, DEST, TOOLS)

    def test_overwrites_without_asking(self) -> None:
        """Overwrite silently, because ``-y`` is not tidiness.

        A resumed stage finds its half-written output already there, and
        without ``-y`` ffmpeg blocks forever on a prompt no one can answer --
        a hang, not an error, in a job that is meant to be resumable.
        """
        assert "-y" in demux_command(SOURCE, DEST, TOOLS)

    def test_never_reads_stdin(self) -> None:
        """``-nostdin`` protects ADR-015's parent-death pipe.

        The process tree holds each child's stdin open to detect a dead parent.
        An ffmpeg that consumes stdin interferes with that, and it also
        swallows keystrokes when the backend runs in a terminal.
        """
        assert "-nostdin" in demux_command(SOURCE, DEST, TOOLS)

    def test_the_destination_is_the_last_argument(self) -> None:
        command = demux_command(SOURCE, DEST, TOOLS)
        assert command[-1] == str(DEST)

    def test_runs_the_configured_ffmpeg(self) -> None:
        assert demux_command(SOURCE, DEST, TOOLS)[0] == str(TOOLS.ffmpeg)


class TestRunProbe:
    def test_returns_a_parsed_probe(self) -> None:
        run = _runner(stdout=json.dumps(_probe_payload()))
        probe = run_probe(SOURCE, TOOLS, run)
        assert probe.duration_s == 600.0
        assert probe.primary_audio is not None
        assert probe.primary_audio.channels == 2

    def test_invokes_ffprobe_once_with_the_built_command(self) -> None:
        run = _runner(stdout=json.dumps(_probe_payload()))
        run_probe(SOURCE, TOOLS, run)
        assert run.calls == [probe_command(SOURCE, TOOLS)]  # type: ignore[attr-defined]

    def test_a_non_zero_exit_raises_with_the_stderr(self) -> None:
        run = _runner(returncode=1, stderr="clip.mp4: Invalid data found")
        with pytest.raises(FfmpegFailed, match="Invalid data found"):
            run_probe(SOURCE, TOOLS, run)

    def test_the_failure_names_the_tool_that_failed(self) -> None:
        run = _runner(returncode=1, stderr="boom")
        with pytest.raises(FfmpegFailed, match="ffprobe"):
            run_probe(SOURCE, TOOLS, run)

    def test_unparseable_output_is_an_unsupported_file_not_a_crash(self) -> None:
        """Report a file problem, not a crash.

        ffprobe exiting zero with junk on stdout is a file problem, and the
        user needs to hear it as one.
        """
        run = _runner(stdout="not json at all")
        with pytest.raises(UnsupportedMedia, match="could not be read"):
            run_probe(SOURCE, TOOLS, run)

    def test_empty_output_is_also_an_unsupported_file(self) -> None:
        with pytest.raises(UnsupportedMedia):
            run_probe(SOURCE, TOOLS, _runner(stdout=""))
