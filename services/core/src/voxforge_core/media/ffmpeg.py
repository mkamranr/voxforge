"""Invoking ffmpeg and ffprobe.

The command lines live here as pure functions and the process call is injected,
so the flags that matter can be tested without the binary being installed. Two
of them matter more than they look:

``-y`` because a resumable job re-enters this stage with a half-written output
already on disk, and an ffmpeg that stops to ask about overwriting hangs rather
than fails. ``-nostdin`` because ADR-015's process tree holds each child's stdin
open as a parent-death pipe, and a child that reads stdin interferes with it.

Where the binaries come from is ADR-021's subject, not this module's. This one
takes their paths and uses them.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from voxforge_core.media.probe import MediaProbe, UnsupportedMedia, parse_probe

__all__ = [
    "CommandResult",
    "CommandRunner",
    "FfmpegFailed",
    "FfmpegTools",
    "demux_command",
    "probe_command",
    "run_probe",
    "run_subprocess",
]

#: What the ASR engine from M3 expects. Demuxing straight to it avoids a
#: second resampling pass over the whole file.
ASR_SAMPLE_RATE_HZ = 16_000
ASR_CHANNELS = 1


@dataclass(frozen=True, slots=True)
class FfmpegTools:
    """Where the two binaries are."""

    ffmpeg: Path
    ffprobe: Path


@dataclass(frozen=True, slots=True)
class CommandResult:
    """What running one of them produced."""

    returncode: int
    stdout: str
    stderr: str


#: Injected so the command lines can be tested without the binaries.
CommandRunner = Callable[[Sequence[str]], CommandResult]


class FfmpegFailed(RuntimeError):
    """A tool exited non-zero.

    Carries the tool's own stderr, because ffmpeg's diagnostics are usually
    better than anything this layer could say about them.
    """

    def __init__(self, tool: str, returncode: int, stderr: str) -> None:
        """Build the message from the tool's own last line of stderr."""
        detail = stderr.strip().splitlines()
        tail = detail[-1] if detail else "no error output"
        super().__init__(f"{tool} exited {returncode}: {tail}")
        self.tool = tool
        self.returncode = returncode
        self.stderr = stderr


def run_subprocess(command: Sequence[str]) -> CommandResult:
    """The real runner. Captures both streams and never uses a shell."""
    completed = subprocess.run(  # noqa: S603 - argv list, no shell
        list(command),
        capture_output=True,
        text=True,
        check=False,
    )
    return CommandResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def probe_command(source: Path, tools: FfmpegTools) -> list[str]:
    """The ffprobe invocation that :func:`run_probe` parses.

    ``-v error`` keeps ffprobe's banner off stderr so a failure's stderr is
    only the failure.
    """
    return [
        str(tools.ffprobe),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(source),
    ]


def demux_command(
    source: Path,
    destination: Path,
    tools: FfmpegTools,
    sample_rate_hz: int = ASR_SAMPLE_RATE_HZ,
    channels: int = ASR_CHANNELS,
) -> list[str]:
    """Extract ``source``'s audio to a WAV at ``destination``.

    The video stream is dropped rather than copied: stage 9 muxes against the
    original file, so carrying the picture through here would be gigabytes of
    scratch nobody reads.
    """
    return [
        str(tools.ffmpeg),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate_hz),
        "-f",
        "wav",
        str(destination),
    ]


def run_probe(
    source: Path,
    tools: FfmpegTools,
    runner: CommandRunner = run_subprocess,
) -> MediaProbe:
    """Probe ``source`` and return what is in it.

    Raises :class:`FfmpegFailed` when ffprobe itself failed, and
    :class:`UnsupportedMedia` when it succeeded but said nothing this pipeline
    can use. The distinction is the user's: the first is a broken tool or a
    missing file, the second is a file to replace.
    """
    result = runner(probe_command(source, tools))
    if result.returncode != 0:
        raise FfmpegFailed("ffprobe", result.returncode, result.stderr)

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise UnsupportedMedia(
            f"{source.name} could not be read: ffprobe returned output that "
            "was not valid JSON",
        ) from error

    if not isinstance(payload, dict):
        raise UnsupportedMedia(
            f"{source.name} could not be read: ffprobe did not describe a file",
        )

    return parse_probe(payload)
