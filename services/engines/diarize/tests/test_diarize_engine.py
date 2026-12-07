"""Diarization plumbing, with a fake pipeline in place of sherpa-onnx."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from voxforge_engine_diarize.__main__ import _handle, _speakers
from voxforge_engine_diarize.engine import DiarizeEngine, read_wav

RATE = 16_000


def _wav(path: Path, seconds: float, rate: int = RATE, channels: int = 1) -> Path:
    frames = np.zeros(int(seconds * rate) * channels, dtype="<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(frames.tobytes())
    return path


@dataclass
class _Segment:
    start: float
    end: float
    speaker: int


class _Result(list[_Segment]):
    def sort_by_start_time(self) -> _Result:
        return _Result(sorted(self, key=lambda s: s.start))


class FakePipeline:
    """Returns fixed turns, out of order, and records what it was given."""

    def __init__(self) -> None:
        """Record nothing yet."""
        self.samples: list[int] = []

    def process(self, samples: np.ndarray) -> _Result:
        self.samples.append(len(samples))
        return _Result([_Segment(2.0, 3.0, 1), _Segment(0.0, 1.5, 0)])


@pytest.fixture
def models(tmp_path: Path) -> tuple[Path, Path]:
    seg, emb = tmp_path / "seg.onnx", tmp_path / "emb.onnx"
    seg.write_bytes(b"x")
    emb.write_bytes(b"x")
    return seg, emb


@pytest.fixture
def engine(models: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> DiarizeEngine:
    engine = DiarizeEngine()
    engine.load(*models)
    fake = FakePipeline()
    built: list[tuple[Any, ...]] = []

    def build(*args: Any) -> FakePipeline:
        built.append(args)
        return fake

    monkeypatch.setattr(engine, "_build", build)
    engine.fake = fake  # type: ignore[attr-defined]
    engine.built = built  # type: ignore[attr-defined]
    return engine


class TestEngine:
    def test_turns_come_back_sorted_with_the_count(
        self, engine: DiarizeEngine, tmp_path: Path
    ) -> None:
        result = engine.diarize(_wav(tmp_path / "a.wav", 4.0))
        assert [(t.start, t.speaker) for t in result.turns] == [(0.0, 0), (2.0, 1)]
        assert result.speakers == 2
        assert result.duration_seconds == pytest.approx(4.0)

    def test_the_count_and_threshold_reach_the_pipeline(
        self, engine: DiarizeEngine, tmp_path: Path
    ) -> None:
        engine.diarize(_wav(tmp_path / "a.wav", 1.0), speakers=3, threshold=0.7)
        assert engine.built[-1][:2] == (3, 0.7)  # type: ignore[attr-defined]

    def test_missing_models_are_refused_at_load(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            DiarizeEngine().load(tmp_path / "nope.onnx", tmp_path / "nope2.onnx")

    def test_nothing_loaded_is_an_error_not_a_crash(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="no models"):
            DiarizeEngine().diarize(_wav(tmp_path / "a.wav", 1.0))


class TestWav:
    def test_reads_16k_mono_as_float(self, tmp_path: Path) -> None:
        samples = read_wav(_wav(tmp_path / "a.wav", 0.5))
        assert samples.dtype == np.float32
        assert len(samples) == RATE // 2

    @pytest.mark.parametrize(("rate", "channels"), [(44_100, 1), (RATE, 2)])
    def test_other_formats_are_refused_not_converted(
        self, tmp_path: Path, rate: int, channels: int
    ) -> None:
        path = _wav(tmp_path / "a.wav", 0.1, rate=rate, channels=channels)
        with pytest.raises(ValueError, match="expected 16 kHz mono"):
            read_wav(path)


class TestProtocol:
    def test_ping_reports_whether_models_are_chosen(self) -> None:
        assert _handle(DiarizeEngine(), "ping", {}) == {"pong": True, "loaded": False}

    def test_diarize_returns_the_engine_shape(
        self, engine: DiarizeEngine, tmp_path: Path
    ) -> None:
        reply = _handle(
            engine, "diarize", {"audio_path": str(_wav(tmp_path / "a.wav", 4.0))}
        )
        assert reply["speakers"] == 2
        assert reply["turns"][0] == {"start": 0.0, "end": 1.5, "speaker": 0}

    def test_an_unknown_method_is_a_bad_request(self) -> None:
        with pytest.raises(ValueError, match="unknown method"):
            _handle(DiarizeEngine(), "dance", {})

    @pytest.mark.parametrize(
        ("raw", "expected"), [(None, None), (0, None), (2, 2), ("3", 3)]
    )
    def test_speakers_zero_or_absent_means_automatic(
        self, raw: Any, expected: int | None
    ) -> None:
        assert _speakers(raw) == expected

    def test_a_negative_count_is_refused(self) -> None:
        with pytest.raises(ValueError):
            _speakers(-1)
