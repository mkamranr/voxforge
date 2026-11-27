"""Patching the voice track in place: the same bytes as building it again.

Every test builds a "before" track, patches it to an "after" layout, and
compares the patched file with a fresh ``write_timeline`` of the after
layout. Equality of bytes is the whole contract (ADR-023): a patch that is
merely close would drift further with every edit.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.dubbing.timeline import Line, Slot, layout, write_timeline
from voxforge_core.dubbing.track import Region, patch_track

RATE = 44_100
TOTAL_S = 12.0


def _speech(path: Path, seconds: float, seed: int) -> Path:
    noise = np.random.default_rng(seed).normal(0.0, 0.1, round(RATE * seconds))
    write_wav(path, AudioBuffer(np.clip(noise, -1, 1).astype(np.float32), RATE))
    return path


def _lines(tmp_path: Path, spec: list[tuple[float, float, int]]) -> list[Line]:
    lines = []
    for index, (start, seconds, seed) in enumerate(spec):
        path = _speech(tmp_path / f"{index}-{seed}.wav", seconds, seed)
        lines.append(Line(index, path, start, round(seconds * RATE)))
    return lines


def _regions(slots: list[Slot]) -> dict[int, Region]:
    return {s.line.index: Region(s.frame, s.line.frames) for s in slots}


BEFORE = [(0.5, 1.5, 0), (3.0, 1.0, 1), (5.0, 1.2, 2), (8.0, 1.0, 3)]


def _check(
    tmp_path: Path,
    after_spec: list[tuple[float, float, int]],
    rewrite: set[int],
    *,
    mark: bool = False,
) -> tuple[Path, Path, list[int]]:
    before = layout(_lines(tmp_path, BEFORE), RATE)
    track = tmp_path / "track.wav"
    write_timeline(track, before, total_s=TOTAL_S, sample_rate=RATE, mark=mark)

    after = layout(_lines(tmp_path, after_spec), RATE)
    result = patch_track(
        track,
        old=_regions(before),
        slots=after,
        rewrite=rewrite,
        total_s=TOTAL_S,
        sample_rate=RATE,
        mark=mark,
    )
    fresh = tmp_path / "fresh.wav"
    write_timeline(fresh, after, total_s=TOTAL_S, sample_rate=RATE, mark=mark)
    return track, fresh, result.rewritten


class TestPatchIsAFreshBuild:
    def test_same_length_new_audio_rewrites_one_line(self, tmp_path: Path) -> None:
        after = list(BEFORE)
        after[1] = (3.0, 1.0, 99)
        track, fresh, rewritten = _check(tmp_path, after, {1})
        assert track.read_bytes() == fresh.read_bytes()
        assert rewritten == [1]

    def test_a_shorter_line_clears_what_it_no_longer_covers(
        self, tmp_path: Path
    ) -> None:
        after = list(BEFORE)
        after[1] = (3.0, 0.4, 99)
        track, fresh, rewritten = _check(tmp_path, after, {1})
        assert track.read_bytes() == fresh.read_bytes()
        assert rewritten == [1]

    def test_a_longer_line_pushes_the_next_and_the_cascade_stops(
        self, tmp_path: Path
    ) -> None:
        after = list(BEFORE)
        after[1] = (3.0, 2.6, 99)  # runs to 5.6 s, past line 2's start
        track, fresh, rewritten = _check(tmp_path, after, {1})
        assert track.read_bytes() == fresh.read_bytes()
        # Line 2 moved; line 3 had slack and stayed put.
        assert rewritten == [1, 2]

    def test_the_first_line(self, tmp_path: Path) -> None:
        after = list(BEFORE)
        after[0] = (0.5, 2.0, 50)
        track, fresh, _ = _check(tmp_path, after, {0})
        assert track.read_bytes() == fresh.read_bytes()

    def test_the_last_line_growing_past_the_end_grows_the_file(
        self, tmp_path: Path
    ) -> None:
        after = list(BEFORE)
        after[3] = (8.0, 5.0, 77)  # ends at 13 s, past the 12 s source
        track, fresh, _ = _check(tmp_path, after, {3})
        assert track.read_bytes() == fresh.read_bytes()
        assert read_wav(track).duration_seconds == pytest.approx(13.0, abs=0.02)

    def test_and_shrinking_back_shrinks_it(self, tmp_path: Path) -> None:
        before = layout(_lines(tmp_path, [*BEFORE[:3], (8.0, 5.0, 77)]), RATE)
        track = tmp_path / "track.wav"
        write_timeline(track, before, total_s=TOTAL_S, sample_rate=RATE, mark=False)
        after = layout(_lines(tmp_path, BEFORE), RATE)

        patch_track(
            track,
            old=_regions(before),
            slots=after,
            rewrite={3},
            total_s=TOTAL_S,
            sample_rate=RATE,
            mark=False,
        )
        fresh = tmp_path / "fresh.wav"
        write_timeline(fresh, after, total_s=TOTAL_S, sample_rate=RATE, mark=False)
        assert track.read_bytes() == fresh.read_bytes()

    def test_a_removed_line_leaves_silence(self, tmp_path: Path) -> None:
        track, fresh, _ = _check(tmp_path, BEFORE[:3], set())
        assert track.read_bytes() == fresh.read_bytes()

    def test_nothing_changed_writes_nothing(self, tmp_path: Path) -> None:
        track, fresh, rewritten = _check(tmp_path, BEFORE, set())
        assert rewritten == []
        assert track.read_bytes() == fresh.read_bytes()


class TestWatermarkSurvivesPatching:
    def test_a_patched_marked_track_is_the_fresh_marked_track(
        self, tmp_path: Path
    ) -> None:
        after = list(BEFORE)
        after[1] = (3.0, 2.6, 99)
        track, fresh, _ = _check(tmp_path, after, {1}, mark=True)
        assert track.read_bytes() == fresh.read_bytes()
        assert watermark.detect(read_wav(track)).detected


def test_a_file_that_is_not_a_wav_is_refused(tmp_path: Path) -> None:
    bogus = tmp_path / "track.wav"
    bogus.write_bytes(b"not a wav at all")
    with pytest.raises(ValueError, match="RIFF"):
        patch_track(
            bogus,
            old={},
            slots=[],
            rewrite=(),
            total_s=1.0,
            sample_rate=RATE,
            mark=False,
        )
