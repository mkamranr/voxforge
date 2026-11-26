"""The media operations the dub pipeline actually asks for.

A thin seam over :mod:`voxforge_core.media.ffmpeg`, and the reason it exists is
testability rather than abstraction: job stages depend on this interface, so
their tests describe what was probed and demuxed without a binary being
installed.

Tool lookup is **lazy**. Resolving it in the constructor would make an absent
ffmpeg break the job registry at import time, turning "you need to install
ffmpeg" into "the backend will not start".
"""

from __future__ import annotations

import shutil
from pathlib import Path

from voxforge_core.media.ffmpeg import (
    ASR_CHANNELS,
    ASR_SAMPLE_RATE_HZ,
    CommandRunner,
    FfmpegFailed,
    FfmpegTools,
    demux_command,
    run_probe,
    run_subprocess,
)
from voxforge_core.media.probe import MediaProbe
from voxforge_core.media.tools import PathLookup, locate_tools

__all__ = ["MediaService"]


class MediaService:
    """Probing and demuxing, backed by a located ffmpeg."""

    def __init__(
        self,
        tools_dir: Path | None,
        runner: CommandRunner = run_subprocess,
        which: PathLookup = shutil.which,
    ) -> None:
        """Build a service that looks for its tools in ``tools_dir``, then PATH."""
        self._tools_dir = tools_dir
        self._runner = runner
        self._which = which
        self._tools: FfmpegTools | None = None

    @property
    def tools(self) -> FfmpegTools:
        """The located binaries, resolved on first use and then remembered.

        Raises :class:`voxforge_core.media.tools.FfmpegUnavailable` if there
        are none, which is what stage 1 of the dub job reports.
        """
        if self._tools is None:
            self._tools = locate_tools(self._tools_dir, self._which)
        return self._tools

    def probe(self, source: Path) -> MediaProbe:
        """What is in ``source``."""
        return run_probe(source, self.tools, self._runner)

    def demux(
        self,
        source: Path,
        destination: Path,
        *,
        sample_rate_hz: int = ASR_SAMPLE_RATE_HZ,
        channels: int = ASR_CHANNELS,
    ) -> None:
        """Write ``source``'s audio to ``destination`` as a WAV.

        16 kHz mono by default, which is what ASR wants. Separation asks for
        the model's rate in stereo, and resampling a stem back down for ASR is
        this same call with a WAV as the source.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        result = self._runner(
            demux_command(source, destination, self.tools, sample_rate_hz, channels)
        )
        if result.returncode != 0:
            raise FfmpegFailed("ffmpeg", result.returncode, result.stderr)
