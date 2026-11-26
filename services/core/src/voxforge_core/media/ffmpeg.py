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
    "retime_command",
    "run_probe",
    "run_subprocess",
]

#: What the ASR engine from M3 expects. Demuxing straight to it avoids a
#: second resampling pass over the whole file.
ASR_SAMPLE_RATE_HZ = 16_000
ASR_CHANNELS = 1

#: The rate a dub's voice is fitted, mixed and encoded at. Piper renders at
#: 22.05 kHz and a bed from separation is 44.1 kHz; converging on the higher
#: one in stage 8 means the mix never resamples the bed.
DUB_SAMPLE_RATE_HZ = 44_100

#: ``atempo`` accepts 0.5 to 100 per instance. The dub caps compression far
#: inside that (``dubbing.rate``), so one instance is always enough, and a
#: value outside it is a caller's bug rather than something to chain around.
_ATEMPO_RANGE = (0.5, 100.0)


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


def retime_command(
    source: Path,
    destination: Path,
    tools: FfmpegTools,
    speed: float,
    sample_rate_hz: int = DUB_SAMPLE_RATE_HZ,
) -> list[str]:
    """Play ``source`` ``speed`` times faster, as mono WAV at the dub's rate.

    ``atempo`` keeps the pitch, which is the point: a line sped up by
    resampling alone would come out higher. At exactly 1.0 the filter is left
    out, so a line that already fits is only resampled, not filtered.
    """
    low, high = _ATEMPO_RANGE
    if not low <= speed <= high:
        raise ValueError(f"speed {speed} is outside atempo's range {low}-{high}")
    tempo = [] if speed == 1.0 else ["-filter:a", f"atempo={speed:.6f}"]
    return [
        str(tools.ffmpeg),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        *tempo,
        "-ac",
        "1",
        "-ar",
        str(sample_rate_hz),
        "-f",
        "wav",
        str(destination),
    ]
