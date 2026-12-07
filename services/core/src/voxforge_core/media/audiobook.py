"""The ffmpeg command that turns a book's chapter WAVs into an ``.m4b``.

One call joins, normalises, encodes and tags (ADR-026):

- the **concat demuxer** reads the chapter WAVs in order without decoding
  them into one file first, which matters at ten hours;
- **loudnorm** brings speech to -18 LUFS, the level audiobook players expect,
  with a true-peak ceiling of -1.5 dBTP. One pass: ffmpeg's two-pass mode
  would read ten hours twice;
- **AAC at 64 kb/s mono**, which is transparent for speech;
- an **ffmetadata** file gives the chapter markers and tags, and the cover,
  when there is one, is attached as a picture;
- the **ipod** muxer writes the MP4 variant audiobook players open as
  ``.m4b``, with its index at the front.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from voxforge_core.media.ffmpeg import FfmpegTools

__all__ = [
    "AUDIOBOOK_BITRATE",
    "AUDIOBOOK_LOUDNESS",
    "audiobook_command",
    "concat_list",
]

AUDIOBOOK_BITRATE = "64k"
#: Integrated loudness, true peak and loudness range for ``loudnorm``.
AUDIOBOOK_LOUDNESS = (-18.0, -1.5, 11.0)
#: AAC at 64 kb/s is encoded at 44.1 kHz; the chapters are upsampled once here.
_OUTPUT_RATE = "44100"


def concat_list(paths: Sequence[Path]) -> str:
    """A concat-demuxer list of ``paths``, quoted for any file name."""
    lines = ["ffconcat version 1.0"]
    for path in paths:
        quoted = str(path).replace("'", "'\\''")
        lines.append(f"file '{quoted}'")
    return "\n".join(lines) + "\n"


def audiobook_command(
    chapter_list: Path,
    metadata: Path,
    destination: Path,
    tools: FfmpegTools,
    *,
    cover: Path | None = None,
) -> list[str]:
    """The command; ``chapter_list`` is a file written by :func:`concat_list`."""
    integrated, peak, spread = AUDIOBOOK_LOUDNESS
    command = [
        str(tools.ffmpeg),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(chapter_list),
        "-i",
        str(metadata),
    ]
    if cover is not None:
        command += ["-i", str(cover)]
    command += ["-map", "0:a", "-map_metadata", "1", "-map_chapters", "1"]
    if cover is not None:
        command += ["-map", "2:v", "-c:v", "copy", "-disposition:v", "attached_pic"]
    command += [
        "-af",
        f"loudnorm=I={integrated}:TP={peak}:LRA={spread}",
        "-ar",
        _OUTPUT_RATE,
        "-ac",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        AUDIOBOOK_BITRATE,
        "-movflags",
        "+faststart",
        "-f",
        "ipod",
        str(destination),
    ]
    return command
