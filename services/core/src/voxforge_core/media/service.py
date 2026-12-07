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
from collections.abc import Callable
from pathlib import Path

from voxforge_core.media.audiobook import audiobook_command
from voxforge_core.media.ffmpeg import (
    ASR_CHANNELS,
    ASR_SAMPLE_RATE_HZ,
    DUB_SAMPLE_RATE_HZ,
    CommandRunner,
    FfmpegFailed,
    FfmpegStopped,
    FfmpegTools,
    StoppableRunner,
    demux_command,
    mux_command,
    retime_command,
    run_probe,
    run_stoppable,
    run_subprocess,
)
from voxforge_core.media.probe import MediaProbe
from voxforge_core.media.tools import PathLookup, locate_tools

__all__ = ["MediaService"]


class MediaService:
    """Probing, demuxing, retiming and muxing, backed by a located ffmpeg."""

    def __init__(
        self,
        tools_dir: Path | None,
        runner: CommandRunner = run_subprocess,
        which: PathLookup = shutil.which,
        stoppable: StoppableRunner = run_stoppable,
    ) -> None:
        """Build a service that looks for its tools in ``tools_dir``, then PATH."""
        self._tools_dir = tools_dir
        self._runner = runner
        self._stoppable = stoppable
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

    def retime(
        self,
        source: Path,
        destination: Path,
        *,
        speed: float,
        sample_rate_hz: int = DUB_SAMPLE_RATE_HZ,
    ) -> None:
        """Write ``source`` sped up by ``speed`` to ``destination``.

        Atomic: ffmpeg writes a sibling and it is renamed into place, so a
        kill mid-write never leaves a truncated file that a resumed stage 8
        would take for a finished one.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(f".{destination.name}.part")
        result = self._runner(
            retime_command(source, partial, self.tools, speed, sample_rate_hz)
        )
        if result.returncode != 0:
            partial.unlink(missing_ok=True)
            raise FfmpegFailed("ffmpeg", result.returncode, result.stderr)
        partial.replace(destination)

    def mux(
        self,
        source: Path,
        voice: Path,
        destination: Path,
        *,
        has_video: bool,
        bed: Path | None = None,
        bed_level: float = 1.0,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        """Write the dubbed file: ``source``'s picture, the new audio.

        Atomic, like :meth:`retime`. The partial keeps the destination's
        extension, because that is how ffmpeg picks the container.

        With ``should_stop``, the call can be abandoned while ffmpeg runs:
        :class:`FfmpegStopped` is raised and no file is left.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(f".{destination.stem}.part{destination.suffix}")
        command = mux_command(
            source,
            voice,
            partial,
            self.tools,
            has_video=has_video,
            bed=bed,
            bed_level=bed_level,
        )
        try:
            result = (
                self._runner(command)
                if should_stop is None
                else self._stoppable(command, should_stop)
            )
        except FfmpegStopped:
            partial.unlink(missing_ok=True)
            raise
        if result.returncode != 0:
            partial.unlink(missing_ok=True)
            raise FfmpegFailed("ffmpeg", result.returncode, result.stderr)
        partial.replace(destination)

    def encode_audiobook(
        self,
        chapter_list: Path,
        metadata: Path,
        destination: Path,
        *,
        cover: Path | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        """Write the ``.m4b`` (``media.audiobook``).

        Atomic, and stoppable, like :meth:`mux`.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(f".{destination.stem}.part{destination.suffix}")
        command = audiobook_command(
            chapter_list, metadata, partial, self.tools, cover=cover
        )
        try:
            result = (
                self._runner(command)
                if should_stop is None
                else self._stoppable(command, should_stop)
            )
        except FfmpegStopped:
            partial.unlink(missing_ok=True)
            raise
        if result.returncode != 0:
            partial.unlink(missing_ok=True)
            raise FfmpegFailed("ffmpeg", result.returncode, result.stderr)
        partial.replace(destination)
