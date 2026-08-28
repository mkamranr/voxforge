"""What is in a media file, and whether the dub pipeline can use it.

Two jobs, kept apart on purpose. ``parse_probe`` turns ffprobe's JSON into
something typed and says nothing about suitability. ``validate_for_dubbing``
decides suitability and says nothing about parsing.

The split matters because the second is stage 1's whole reason to exist: every
refusal it makes here is one the pipeline would otherwise discover after the
expensive stages have already run.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "AudioStream",
    "MediaProbe",
    "UnsupportedMedia",
    "VideoStream",
    "parse_probe",
    "validate_for_dubbing",
]


class UnsupportedMedia(Exception):
    """A file the dub pipeline cannot work with, and the reason why.

    The message is shown to the user, so it names the property that failed
    rather than the function that noticed.
    """


@dataclass(frozen=True, slots=True)
class AudioStream:
    """One audio track in a container."""

    index: int
    codec: str
    sample_rate_hz: int | None
    channels: int | None
    duration_s: float | None


@dataclass(frozen=True, slots=True)
class VideoStream:
    """One video track in a container."""

    index: int
    codec: str
    width: int | None
    height: int | None
    duration_s: float | None


@dataclass(frozen=True, slots=True)
class MediaProbe:
    """Everything stage 1 needs to know about the input."""

    duration_s: float
    audio: tuple[AudioStream, ...]
    video: tuple[VideoStream, ...]

    @property
    def has_video(self) -> bool:
        """Whether there is a picture to mux back onto."""
        return bool(self.video)

    @property
    def primary_audio(self) -> AudioStream | None:
        """The track that gets dubbed.

        The lowest-indexed one: containers put the main programme audio first,
        and later tracks are commentary, descriptive audio, or other languages.
        Choosing by index is a convention rather than a guarantee, which is why
        M6's per-project settings will let it be overridden.
        """
        if not self.audio:
            return None
        return min(self.audio, key=lambda stream: stream.index)


def _optional_float(value: Any) -> float | None:
    """A duration ffprobe may report as absent, ``N/A``, or a numeric string."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_probe(payload: Mapping[str, Any]) -> MediaProbe:
    """Turn an ffprobe JSON payload into a :class:`MediaProbe`.

    Raises :class:`UnsupportedMedia` when the payload is not one this pipeline
    can reason about at all -- which is different from a file it can read but
    will not dub. That second judgement is ``validate_for_dubbing``'s.
    """
    streams = payload.get("streams")
    if streams is None:
        raise UnsupportedMedia(
            "ffprobe reported no streams section; the file is not a media "
            "container this build can read",
        )

    duration = _optional_float(payload.get("format", {}).get("duration"))
    if duration is None:
        raise UnsupportedMedia(
            "the container reports no readable duration, so the pipeline "
            "cannot time segments against it",
        )

    audio: list[AudioStream] = []
    video: list[VideoStream] = []
    for stream in streams:
        kind = stream.get("codec_type")
        if kind == "audio":
            audio.append(
                AudioStream(
                    index=int(stream.get("index", 0)),
                    codec=str(stream.get("codec_name", "unknown")),
                    sample_rate_hz=_optional_int(stream.get("sample_rate")),
                    channels=_optional_int(stream.get("channels")),
                    duration_s=_optional_float(stream.get("duration")),
                )
            )
        elif kind == "video":
            video.append(
                VideoStream(
                    index=int(stream.get("index", 0)),
                    codec=str(stream.get("codec_name", "unknown")),
                    width=_optional_int(stream.get("width")),
                    height=_optional_int(stream.get("height")),
                    duration_s=_optional_float(stream.get("duration")),
                )
            )

    return MediaProbe(duration_s=duration, audio=tuple(audio), video=tuple(video))


def validate_for_dubbing(probe: MediaProbe) -> None:
    """Refuse now what the pipeline could only refuse expensively later.

    Returns nothing and raises :class:`UnsupportedMedia` on the first
    disqualifying property. Audio-only input is accepted: dubbing a podcast is
    dubbing, and the mux stage writes an audio container when there is no
    picture.
    """
    if probe.primary_audio is None:
        raise UnsupportedMedia(
            "the file has no audio track, so there is nothing to dub",
        )
    if probe.duration_s <= 0:
        raise UnsupportedMedia(
            "the file reports zero duration, so there is nothing to dub",
        )
