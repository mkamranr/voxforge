"""Laying lines out on the voice track: scheduling, streaming, marking."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from voxforge_core.audio import watermark
from voxforge_core.audio.watermark import HOP_SAMPLES
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.dubbing.timeline import FADE_S, Line, layout, write_timeline

RATE = 44_100


HOP_S = HOP_SAMPLES / RATE


def _tone(path: Path, seconds: float, rate: int = RATE, seed: int = 0) -> Path:
    """Broadband, like speech: a pure tone has nothing in the watermark band."""
    noise = np.random.default_rng(seed).normal(0.0, 0.1, int(rate * seconds))
    write_wav(path, AudioBuffer(np.clip(noise, -1, 1).astype(np.float32), rate))
    return path


def _line(index: int, path: str, start_s: float, seconds: float) -> Line:
    return Line(index, Path(path), start_s, round(seconds * RATE))


class TestLayout:
    def test_lines_that_fit_start_on_the_grid_where_they_were_said(self) -> None:
        slots = layout([_line(0, "a", 0.0, 1.0), _line(1, "b", 2.0, 1.0)], RATE)
        assert [s.frame for s in slots] == [
            0,
            round(2 * RATE / HOP_SAMPLES) * HOP_SAMPLES,
        ]
        assert all(s.delayed_s(RATE) == 0.0 for s in slots)
        assert all(s.frame % HOP_SAMPLES == 0 for s in slots)

    def test_a_line_that_would_overlap_is_pushed_back_not_overlaid(self) -> None:
        slots = layout([_line(0, "a", 0.0, 2.5), _line(1, "b", 2.0, 1.0)], RATE)
        assert slots[1].frame >= slots[0].end
        assert slots[1].frame - slots[0].end < HOP_SAMPLES
        assert slots[1].delayed_s(RATE) == pytest.approx(0.5, abs=HOP_S)

    def test_a_delay_carries_on_down_the_line(self) -> None:
        slots = layout(
            [
                _line(0, "a", 0.0, 3.0),
                _line(1, "b", 2.0, 1.0),
                _line(2, "c", 3.5, 1.0),
            ],
            RATE,
        )
        # Each push-back can land up to one hop late, so two in a row: two.
        assert [s.frame / RATE for s in slots] == pytest.approx(
            [0.0, 3.0, 4.0], abs=2 * HOP_S
        )

    def test_input_order_does_not_matter(self) -> None:
        lines = [_line(1, "b", 2.0, 1.0), _line(0, "a", 0.0, 1.0)]
        assert [s.line.index for s in layout(lines, RATE)] == [0, 1]


class TestWriteTimeline:
    def test_pads_to_the_source_length_and_places_each_line(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 1.0)
        destination = tmp_path / "voice.wav"

        length = write_timeline(
            destination,
            layout([Line(0, line, 2.0, RATE)], RATE),
            total_s=5.0,
            sample_rate=RATE,
            mark=False,
        )

        track = read_wav(destination)
        assert length == pytest.approx(5.0)
        assert track.duration_seconds == pytest.approx(5.0)
        onset = int(np.flatnonzero(track.samples)[0])
        start = layout([Line(0, line, 2.0, RATE)], RATE)[0].frame
        # On the watermark's hop grid, within one hop of where it was said;
        # the first sound is inside the line's fade-in.
        assert start % HOP_SAMPLES == 0
        assert abs(start - 2 * RATE) < HOP_SAMPLES
        assert not track.samples[:start].any()
        assert start <= onset < start + round(FADE_S * RATE)

    def test_runs_past_the_end_rather_than_cutting_the_last_line(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 2.0)
        length = write_timeline(
            tmp_path / "voice.wav",
            layout([Line(0, line, 4.0, 2 * RATE)], RATE),
            total_s=5.0,
            sample_rate=RATE,
            mark=False,
        )
        assert length == pytest.approx(6.0, abs=HOP_S)

    def test_marks_each_line_when_asked(self, tmp_path: Path) -> None:
        line = _tone(tmp_path / "line.wav", 3.0)
        marked, plain = tmp_path / "marked.wav", tmp_path / "plain.wav"
        placements = layout([Line(0, line, 0.5, 3 * RATE)], RATE)

        write_timeline(marked, placements, total_s=4.0, sample_rate=RATE, mark=True)
        write_timeline(plain, placements, total_s=4.0, sample_rate=RATE, mark=False)

        assert watermark.detect(read_wav(marked)).detected
        assert not watermark.detect(read_wav(plain)).detected

    def test_lines_marked_apart_detect_as_one_track(self, tmp_path: Path) -> None:
        """Off-grid starts, in different chip phases: the case that needs care."""
        lines = [
            Line(i, _tone(tmp_path / f"{i}.wav", 1.2, seed=i), start, round(1.2 * RATE))
            for i, start in enumerate([0.37, 2.01, 3.93, 6.3])
        ]
        destination = tmp_path / "voice.wav"

        write_timeline(
            destination, layout(lines, RATE), total_s=8.0, sample_rate=RATE, mark=True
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
                layout([Line(0, line, 0.0, 22_050)], RATE),
                total_s=2.0,
                sample_rate=RATE,
                mark=False,
            )

        assert not destination.exists()


class TestFades:
    def test_every_line_starts_and_ends_at_silence(self, tmp_path: Path) -> None:
        line = _tone(tmp_path / "line.wav", 1.0)
        destination = tmp_path / "voice.wav"
        slots = layout([Line(0, line, 1.0, RATE)], RATE)
        write_timeline(destination, slots, total_s=3.0, sample_rate=RATE, mark=False)

        samples = read_wav(destination).samples
        start, end = slots[0].frame, slots[0].end
        assert samples[start] == 0.0
        assert abs(samples[end - 1]) < 0.01
        fade = round(FADE_S * RATE)
        # The first few frames are quieter than the unfaded body.
        assert (
            np.abs(samples[start : start + fade // 4]).max()
            < np.abs(samples[start + fade : start + 4 * fade]).max()
        )

    def test_a_line_whose_file_changed_after_layout_is_refused(
        self, tmp_path: Path
    ) -> None:
        line = _tone(tmp_path / "line.wav", 1.0)
        with pytest.raises(ValueError, match="changed after the layout"):
            write_timeline(
                tmp_path / "voice.wav",
                layout([Line(0, line, 0.0, RATE + 5)], RATE),
                total_s=2.0,
                sample_rate=RATE,
                mark=False,
            )
