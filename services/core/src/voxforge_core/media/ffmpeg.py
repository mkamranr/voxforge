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
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from voxforge_core.media.probe import MediaProbe, UnsupportedMedia, parse_probe

__all__ = [
    "CommandResult",
    "CommandRunner",
    "FfmpegFailed",
    "FfmpegStopped",
    "FfmpegTools",
    "StoppableRunner",
    "demux_command",
    "mux_command",
    "probe_command",
    "retime_command",
    "run_probe",
    "run_stoppable",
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
#: The same, for a call that can be abandoned while it runs: the second
#: argument is asked repeatedly, and True stops the tool.
StoppableRunner = Callable[[Sequence[str], Callable[[], bool]], CommandResult]

#: How often a stoppable call asks whether to stop.
_STOP_POLL_S = 0.2


class FfmpegStopped(RuntimeError):
    """A stoppable call was stopped before the tool finished."""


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


def run_stoppable(
    command: Sequence[str], should_stop: Callable[[], bool]
) -> CommandResult:
    """Run a tool, killing it if ``should_stop`` says so while it runs.

    For the export (ADR-023): a two-hour mux takes minutes, and a re-dub
    queued behind it would otherwise wait for all of them. Output goes to
    temporary files rather than pipes, so a chatty tool cannot block on a
    full pipe while nobody reads it.
    """
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
        process = subprocess.Popen(  # noqa: S603 - argv list, no shell
            list(command), stdout=out, stderr=err, text=True
        )
        try:
            while process.poll() is None:
                if should_stop():
                    process.kill()
                    process.wait()
                    raise FfmpegStopped(f"{Path(command[0]).name} was stopped")
                time.sleep(_STOP_POLL_S)
        except BaseException:
            if process.poll() is None:
                process.kill()
                process.wait()
            raise
        out.seek(0)
        err.seek(0)
        return CommandResult(process.returncode, out.read(), err.read())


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


#: AAC at this rate is transparent for speech over a music bed, and is what
#: ffmpeg's native encoder handles well. The LGPL build has no libfdk.
DUB_AUDIO_BITRATE = "192k"


def mux_command(
    source: Path,
    voice: Path,
    destination: Path,
    tools: FfmpegTools,
    *,
    has_video: bool,
    bed: Path | None = None,
    bed_level: float = 1.0,
) -> list[str]:
    """Mix ``voice`` over ``bed`` and put it in ``source``'s picture.

    One call for the mix, the encode and the mux, so the audio is encoded
    exactly once. The video stream is **copied**, never re-encoded: it costs
    nothing, loses nothing, and needs no encoder the LGPL build lacks
    (ADR-021's amendment). Only the first video stream is kept, and none of
    the source's audio: without a bed, the dub replaces the original track.

    ``normalize=0`` keeps amix from halving both inputs, which would leave
    the voice 6 dB quieter than it was rendered for no reason.
    """
    if not 0.0 <= bed_level <= 1.0:
        raise ValueError(f"bed_level {bed_level} is outside 0..1")
    command = [
        str(tools.ffmpeg),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-i",
        str(voice),
    ]
    if bed is not None:
        command += [
            "-i",
            str(bed),
            "-filter_complex",
            f"[1:a]aformat=channel_layouts=stereo[voice];"
            f"[2:a]volume={bed_level:.4f},aformat=channel_layouts=stereo[bed];"
            "[voice][bed]amix=inputs=2:duration=longest:normalize=0[mix]",
            "-map",
            "[mix]",
        ]
    else:
        command += ["-map", "1:a:0", "-ac", "2"]
    if has_video:
        command += ["-map", "0:v:0", "-c:v", "copy"]
    command += ["-c:a", "aac", "-b:a", DUB_AUDIO_BITRATE]
    if destination.suffix.lower() in {".mp4", ".m4a", ".mov", ".m4v"}:
        # The index at the front, so the file plays while it downloads.
        command += ["-movflags", "+faststart"]
    command.append(str(destination))
    return command
