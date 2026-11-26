"""Stages 8 and 9's ffmpeg calls against a real ffmpeg.

The unit tests check the command lines. This checks that ffmpeg accepts them
and that what comes out is what the next step needs: a stretched line at
44.1 kHz, and a file with the source's picture copied and one stereo AAC
track.

Skipped without an ffmpeg new enough for ``amix``'s ``normalize`` option
(4.4, 2021). The api image ships 8.1 (ADR-021); a developer's PATH may not.
Point ``VOXFORGE_FFMPEG_DIR`` at the image's build to run it on a host.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.config import Settings
from voxforge_core.media.service import MediaService
from voxforge_core.media.tools import FfmpegUnavailable, locate_tools


def _service() -> MediaService | None:
    directory = Settings(_env_file=None).ffmpeg_dir
    try:
        tools = locate_tools(directory)
    except FfmpegUnavailable:
        return None
    help_text = subprocess.run(  # noqa: S603
        [str(tools.ffmpeg), "-hide_banner", "-h", "filter=amix"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return MediaService(directory) if "normalize" in help_text else None


SERVICE = _service()
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(SERVICE is None, reason="no ffmpeg 4.4 or newer"),
]


def _ffmpeg(*args: str) -> None:
    assert SERVICE is not None
    subprocess.run(  # noqa: S603
        [str(SERVICE.tools.ffmpeg), "-v", "error", "-y", *args], check=True
    )


def _streams(path: Path) -> list[dict[str, object]]:
    assert SERVICE is not None
    out = subprocess.run(  # noqa: S603
        [
            str(SERVICE.tools.ffprobe),
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,channels",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    streams = json.loads(out)["streams"]
    assert isinstance(streams, list)
    return streams


@pytest.fixture
def line(tmp_path: Path) -> Path:
    path = tmp_path / "line.wav"
    noise = np.random.default_rng(0).normal(0, 0.1, 22_050 * 2)
    write_wav(path, AudioBuffer(noise.astype(np.float32), 22_050))
    return path


def test_retime_stretches_and_resamples(tmp_path: Path, line: Path) -> None:
    assert SERVICE is not None
    out = tmp_path / "fit.wav"

    SERVICE.retime(line, out, speed=1.15)

    fitted = read_wav(out)
    assert fitted.sample_rate == 44_100
    # atempo in 8.1 flushes about 20 ms of tail past the exact ratio, which is
    # why stage 8 records the file's length rather than the plan's.
    assert fitted.duration_seconds == pytest.approx(2.0 / 1.15, abs=0.05)


@pytest.mark.parametrize("with_bed", [False, True])
def test_mux_copies_the_picture_and_writes_one_stereo_aac_track(
    tmp_path: Path, line: Path, with_bed: bool
) -> None:
    assert SERVICE is not None
    source = tmp_path / "clip.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", "3", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(source),
    )  # fmt: skip
    voice = tmp_path / "voice.wav"
    SERVICE.retime(line, voice, speed=1.0)
    bed = None
    if with_bed:
        bed = tmp_path / "bed.wav"
        _ffmpeg(
            "-f", "lavfi", "-i", "anoisesrc=d=3:c=pink:r=44100:a=0.05",
            "-ac", "2", str(bed),
        )  # fmt: skip
    out = tmp_path / "exports" / "clip.de.mp4"

    SERVICE.mux(source, voice, out, has_video=True, bed=bed, bed_level=0.5)

    streams = {str(s["codec_type"]): s for s in _streams(out)}
    assert streams["video"]["codec_name"] == "mpeg4", "copied, not re-encoded"
    assert streams["audio"]["codec_name"] == "aac"
    assert streams["audio"]["channels"] == 2
    assert len(_streams(out)) == 2, "the source's own audio is not carried over"
