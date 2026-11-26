"""Laying lines out on the voice track: scheduling, streaming, marking."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from voxforge_core.audio import watermark
from voxforge_core.audio.watermark import HOP_SAMPLES
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.dubbing.timeline import Line, schedule, write_timeline

RATE = 44_100


HOP_S = HOP_SAMPLES / RATE


def _tone(path: Path, seconds: float, rate: int = RATE, seed: int = 0) -> Path:
    """Broadband, like speech: a pure tone has nothing in the watermark band."""
    noise = np.random.default_rng(seed).normal(0.0, 0.1, int(rate * seconds))
    write_wav(path, AudioBuffer(np.clip(noise, -1, 1).astype(np.float32), rate))
    return path


class TestSchedule:
    def test_lines_that_fit_start_where_they_were_said(self) -> None:
        lines = [
            Line(0, Path("a"), 0.0, 1.0),
            Line(1, Path("b"), 2.0, 1.0),
        ]
        assert [p.start_s for p in schedule(lines)] == [0.0, 2.0]
        assert all(p.delayed_s == 0.0 for p in schedule(lines))

    def test_a_line_that_would_overlap_is_pushed_back_not_overlaid(self) -> None:
        placements = schedule(
            [Line(0, Path("a"), 0.0, 2.5), Line(1, Path("b"), 2.0, 1.0)]
        )
        assert placements[1].start_s == pytest.approx(2.5)
        assert placements[1].delayed_s == pytest.approx(0.5)

    def test_a_delay_carries_on_down_the_line(self) -> None:
        placements = schedule(
            [
                Line(0, Path("a"), 0.0, 3.0),
                Line(1, Path("b"), 2.0, 1.0),
                Line(2, Path("c"), 3.5, 1.0),
            ]
        )
        assert [p.start_s for p in placements] == pytest.approx([0.0, 3.0, 4.0])

    def test_input_order_does_not_matter(self) -> None:
        lines = [Line(1, Path("b"), 2.0, 1.0), Line(0, Path("a"), 0.0, 1.0)]
        assert [p.line.index for p in schedule(lines)] == [0, 1]


class TestWriteTimeline:
    def test_pads_to_the_source_length_and_places_each_line(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 1.0)
        destination = tmp_path / "voice.wav"

        length = write_timeline(
            destination,
            schedule([Line(0, line, 2.0, 1.0)]),
            total_s=5.0,
            sample_rate=RATE,
            mark=False,
        )

        track = read_wav(destination)
        assert length == pytest.approx(5.0)
        assert track.duration_seconds == pytest.approx(5.0)
        onset = int(np.flatnonzero(track.samples)[0])
        # On the watermark's hop grid, within one hop of where it was said.
        assert onset % HOP_SAMPLES == 0
        assert abs(onset - 2 * RATE) < HOP_SAMPLES

    def test_runs_past_the_end_rather_than_cutting_the_last_line(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 2.0)
        length = write_timeline(
            tmp_path / "voice.wav",
            schedule([Line(0, line, 4.0, 2.0)]),
            total_s=5.0,
            sample_rate=RATE,
            mark=False,
        )
        assert length == pytest.approx(6.0, abs=HOP_S)

    def test_marks_each_line_when_asked(self, tmp_path: Path) -> None:
        line = _tone(tmp_path / "line.wav", 3.0)
        marked, plain = tmp_path / "marked.wav", tmp_path / "plain.wav"
        placements = schedule([Line(0, line, 0.5, 3.0)])

        write_timeline(marked, placements, total_s=4.0, sample_rate=RATE, mark=True)
        write_timeline(plain, placements, total_s=4.0, sample_rate=RATE, mark=False)

        assert watermark.detect(read_wav(marked)).detected
        assert not watermark.detect(read_wav(plain)).detected

    def test_lines_marked_apart_detect_as_one_track(self, tmp_path: Path) -> None:
        """Off-grid starts, in different chip phases: the case that needs care."""
        lines = [
            Line(i, _tone(tmp_path / f"{i}.wav", 1.2, seed=i), start, 1.2)
            for i, start in enumerate([0.37, 2.01, 3.93, 6.3])
        ]
        destination = tmp_path / "voice.wav"

        write_timeline(
            destination, schedule(lines), total_s=8.0, sample_rate=RATE, mark=True
        )

        assert watermark.detect(read_wav(destination)).detected

    def test_a_line_at_the_wrong_rate_is_refused_and_nothing_is_left(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 1.0, rate=22_050)
        destination = tmp_path / "out" / "voice.wav"

        with pytest.raises(ValueError, match="22050 Hz"):
            write_timeline(
                destination,
                schedule([Line(0, line, 0.0, 1.0)]),
                total_s=2.0,
                sample_rate=RATE,
                mark=False,
            )

        assert not destination.exists()
