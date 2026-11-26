"""Separation plumbing, with a fake model in place of Demucs."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from voxforge_engine_demucs.__main__ import serve
from voxforge_engine_demucs.audio import Audio, read_wav, write_wav
from voxforge_engine_demucs.engine import DemucsEngine

RATE = 44100


class HalvesModel:
    """Splits a mixture into four stems: vocals is half, the rest a sixth each."""

    sample_rate = RATE
    channels = 2

    def __init__(self) -> None:
        """Record nothing yet."""
        self.calls: list[tuple[tuple[int, ...], int]] = []

    def separate(self, mixture: Audio, shifts: int) -> dict[str, Audio]:
        self.calls.append((mixture.shape, shifts))
        sixth = mixture / 6
        return {"vocals": mixture / 2, "drums": sixth, "bass": sixth, "other": sixth}


def _tone(channels: int, seconds: float = 0.5, rate: int = RATE) -> Audio:
    t = np.arange(int(seconds * rate), dtype=np.float32) / rate
    wave = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    return np.tile(wave, (channels, 1))


def _model_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "htdemucs"
    directory.mkdir()
    (directory / "955717e8-8726e21a.th").write_bytes(b"checkpoint")
    return directory


def _engine(model: HalvesModel, loads: list[Path] | None = None) -> DemucsEngine:
    def loader(checkpoint: Path, _threads: int) -> HalvesModel:
        if loads is not None:
            loads.append(checkpoint)
        return model

    return DemucsEngine(loader=loader)


class TestAudio:
    def test_round_trips_within_one_quantisation_step(self, tmp_path: Path) -> None:
        original = _tone(2)
        write_wav(tmp_path / "x.wav", original, RATE)

        read, rate = read_wav(tmp_path / "x.wav")

        assert rate == RATE
        assert read.shape == original.shape
        assert np.max(np.abs(read - original)) <= 1 / 32768 + 1e-6

    def test_overshoot_is_clipped_not_wrapped(self, tmp_path: Path) -> None:
        loud = np.full((1, 100), 1.5, dtype=np.float32)
        write_wav(tmp_path / "x.wav", loud, RATE)

        read, _ = read_wav(tmp_path / "x.wav")

        assert read.min() > 0.99, "a wrapped sample would be negative"

    def test_leaves_no_partial_file(self, tmp_path: Path) -> None:
        write_wav(tmp_path / "x.wav", _tone(1), RATE)
        assert [p.name for p in tmp_path.iterdir()] == ["x.wav"]


class TestSeparate:
    def test_writes_vocals_and_the_sum_of_everything_else(self, tmp_path: Path) -> None:
        mixture = _tone(2)
        write_wav(tmp_path / "mix.wav", mixture, RATE)
        engine = _engine(HalvesModel())
        engine.load(_model_dir(tmp_path))

        result = engine.separate(
            tmp_path / "mix.wav", tmp_path / "v.wav", tmp_path / "b.wav"
        )

        vocals, _ = read_wav(tmp_path / "v.wav")
        bed, _ = read_wav(tmp_path / "b.wav")
        assert np.allclose(vocals, mixture / 2, atol=2e-4)
        assert np.allclose(bed, mixture / 2, atol=2e-4)
        assert result["sample_rate"] == RATE
        assert result["duration_s"] == pytest.approx(0.5)

    def test_mono_input_is_widened_for_a_stereo_model(self, tmp_path: Path) -> None:
        model = HalvesModel()
        write_wav(tmp_path / "mix.wav", _tone(1), RATE)
        engine = _engine(model)
        engine.load(_model_dir(tmp_path))

        engine.separate(tmp_path / "mix.wav", tmp_path / "v.wav", tmp_path / "b.wav")

        assert model.calls[0][0][0] == 2

    def test_the_wrong_rate_is_refused_before_the_model_runs(
        self, tmp_path: Path
    ) -> None:
        model = HalvesModel()
        write_wav(tmp_path / "mix.wav", _tone(2, rate=16000), 16000)
        engine = _engine(model)
        engine.load(_model_dir(tmp_path))

        with pytest.raises(ValueError, match="16000 Hz"):
            engine.separate(
                tmp_path / "mix.wav", tmp_path / "v.wav", tmp_path / "b.wav"
            )
        assert model.calls == []

    def test_refuses_before_loading(self, tmp_path: Path) -> None:
        with pytest.raises(RuntimeError, match="no model"):
            _engine(HalvesModel()).separate(
                tmp_path / "a.wav", tmp_path / "v.wav", tmp_path / "b.wav"
            )

    def test_reloading_is_free(self, tmp_path: Path) -> None:
        loads: list[Path] = []
        engine = _engine(HalvesModel(), loads)
        model_dir = _model_dir(tmp_path)

        engine.load(model_dir)
        engine.load(model_dir)

        assert len(loads) == 1

    def test_a_directory_without_one_checkpoint_is_not_found(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(FileNotFoundError, match="found 0"):
            _engine(HalvesModel()).load(tmp_path)


def _session(engine: DemucsEngine, *requests: dict[str, Any]) -> list[dict[str, Any]]:
    stdin = io.StringIO("".join(json.dumps(r) + "\n" for r in requests))
    stdout = io.StringIO()
    serve(engine, stdin, stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


class TestProtocol:
    def test_load_then_separate(self, tmp_path: Path) -> None:
        write_wav(tmp_path / "mix.wav", _tone(2), RATE)
        replies = _session(
            _engine(HalvesModel()),
            {
                "id": 1,
                "method": "load",
                "params": {"model_dir": str(_model_dir(tmp_path))},
            },
            {
                "id": 2,
                "method": "separate",
                "params": {
                    "audio_path": str(tmp_path / "mix.wav"),
                    "vocals_path": str(tmp_path / "v.wav"),
                    "bed_path": str(tmp_path / "b.wav"),
                },
            },
        )

        assert replies[0]["result"] == {"model": "htdemucs"}
        assert replies[1]["ok"] is True
        assert replies[1]["result"]["stems"] == ["bass", "drums", "other", "vocals"]
        assert (tmp_path / "b.wav").is_file()

    def test_a_missing_input_is_not_found(self, tmp_path: Path) -> None:
        replies = _session(
            _engine(HalvesModel()),
            {
                "id": 1,
                "method": "load",
                "params": {"model_dir": str(_model_dir(tmp_path))},
            },
            {
                "id": 2,
                "method": "separate",
                "params": {
                    "audio_path": str(tmp_path / "nope.wav"),
                    "vocals_path": str(tmp_path / "v.wav"),
                    "bed_path": str(tmp_path / "b.wav"),
                },
            },
        )
        assert replies[1]["error"]["code"] == "not_found"

    def test_unknown_methods_are_refused(self) -> None:
        replies = _session(_engine(HalvesModel()), {"id": 1, "method": "dance"})
        assert replies[0]["error"]["code"] == "bad_request"
