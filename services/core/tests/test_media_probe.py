"""Reading ffprobe's answer, and refusing a file before a pipeline starts on it.

Stage 1 of the dub job exists to fail fast. Every case here is one a
forty-minute pipeline would otherwise discover at minute thirty-nine.
"""

from __future__ import annotations

from typing import Any

import pytest

from voxforge_core.media.probe import (
    MediaProbe,
    UnsupportedMedia,
    parse_probe,
    validate_for_dubbing,
)


def _payload(streams: list[dict[str, Any]], duration: str = "600.0") -> dict[str, Any]:
    """An ffprobe ``-print_format json -show_streams -show_format`` payload."""
    return {"streams": streams, "format": {"duration": duration}}


def _audio(**overrides: Any) -> dict[str, Any]:
    stream = {
        "index": 1,
        "codec_type": "audio",
        "codec_name": "aac",
        "sample_rate": "48000",
        "channels": 2,
        "duration": "600.0",
    }
    return {**stream, **overrides}


def _video(**overrides: Any) -> dict[str, Any]:
    stream = {
        "index": 0,
        "codec_type": "video",
        "codec_name": "h264",
        "width": 1920,
        "height": 1080,
        "duration": "600.0",
    }
    return {**stream, **overrides}


class TestParsing:
    def test_reads_an_audio_and_a_video_stream(self) -> None:
        probe = parse_probe(_payload([_video(), _audio()]))
        assert len(probe.video) == 1
        assert len(probe.audio) == 1
        assert probe.audio[0].sample_rate_hz == 48000
        assert probe.audio[0].channels == 2
        assert probe.video[0].width == 1920

    def test_reads_the_container_duration(self) -> None:
        assert parse_probe(_payload([_audio()], duration="123.5")).duration_s == 123.5

    def test_ignores_streams_that_are_neither_audio_nor_video(self) -> None:
        # Subtitle and data streams are common and are not this pipeline's business.
        subtitle = {"index": 2, "codec_type": "subtitle", "codec_name": "mov_text"}
        probe = parse_probe(_payload([_video(), _audio(), subtitle]))
        assert len(probe.audio) == 1
        assert len(probe.video) == 1

    def test_survives_a_stream_with_no_duration_of_its_own(self) -> None:
        """Streams in some containers carry no duration. The container's stands."""
        probe = parse_probe(_payload([_audio(duration=None)]))
        assert probe.audio[0].duration_s is None
        assert probe.duration_s == 600.0

    def test_rejects_a_payload_with_no_streams_key(self) -> None:
        with pytest.raises(UnsupportedMedia, match="no streams"):
            parse_probe({"format": {"duration": "1.0"}})

    def test_rejects_an_unreadable_duration(self) -> None:
        with pytest.raises(UnsupportedMedia, match="duration"):
            parse_probe(_payload([_audio()], duration="N/A"))

    def test_primary_audio_is_the_lowest_indexed_audio_stream(self) -> None:
        probe = parse_probe(
            _payload([_video(), _audio(index=3), _audio(index=1)]),
        )
        primary = probe.primary_audio
        assert primary is not None
        assert primary.index == 1

    def test_primary_audio_is_none_when_there_is_none(self) -> None:
        assert parse_probe(_payload([_video()])).primary_audio is None


class TestValidation:
    def test_accepts_an_ordinary_video(self) -> None:
        validate_for_dubbing(parse_probe(_payload([_video(), _audio()])))

    def test_accepts_audio_with_no_video(self) -> None:
        """Dubbing a podcast is dubbing. The mux stage writes audio only."""
        validate_for_dubbing(parse_probe(_payload([_audio()])))

    def test_rejects_a_file_with_no_audio_track(self) -> None:
        with pytest.raises(UnsupportedMedia, match="no audio"):
            validate_for_dubbing(parse_probe(_payload([_video()])))

    def test_rejects_a_zero_length_file(self) -> None:
        with pytest.raises(UnsupportedMedia, match="zero"):
            validate_for_dubbing(parse_probe(_payload([_audio()], duration="0.0")))

    def test_the_message_names_the_file_property_that_failed(self) -> None:
        """An error a user cannot act on is barely better than a crash."""
        with pytest.raises(UnsupportedMedia) as caught:
            validate_for_dubbing(parse_probe(_payload([_video()])))
        assert "audio" in str(caught.value).lower()


class TestMediaProbeType:
    def test_is_immutable(self) -> None:
        probe = parse_probe(_payload([_audio()]))
        with pytest.raises(AttributeError):
            probe.duration_s = 1.0  # type: ignore[misc]

    def test_reports_whether_it_has_video(self) -> None:
        assert parse_probe(_payload([_video(), _audio()])).has_video is True
        assert parse_probe(_payload([_audio()])).has_video is False


class TestConstruction:
    def test_a_probe_can_be_built_without_going_through_ffprobe(self) -> None:
        """The dataclass is the interface; parsing is one way to reach it."""
        probe = MediaProbe(duration_s=10.0, audio=(), video=())
        assert probe.has_video is False
        assert probe.primary_audio is None
