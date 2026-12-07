"""Chapter layout, chapter WAVs, chapter metadata and the m4b command."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from voxforge_core.audio import watermark
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav
from voxforge_core.longform.assembly import (
    BOOK_SAMPLE_RATE_HZ,
    PERIOD_FRAMES,
    Pauses,
    Piece,
    chapter_address,
    chapter_layout,
    ffmetadata,
    write_chapter,
)
from voxforge_core.media.audiobook import audiobook_command, concat_list
from voxforge_core.media.ffmpeg import FfmpegTools

RATE = BOOK_SAMPLE_RATE_HZ


def _speechlike(seconds: float, seed: int) -> AudioBuffer:
    """Noise shaped by a slow envelope: enough spectrum for the watermark."""
    rng = np.random.default_rng(seed)
    count = int(seconds * RATE)
    envelope = 0.5 + 0.5 * np.sin(np.linspace(0, 12 * np.pi, count))
    samples = (rng.standard_normal(count) * 0.15 * envelope).astype(np.float32)
    return AudioBuffer(samples=samples, sample_rate=RATE)


def _piece(tmp_path: Path, name: str, seconds: float, *, title: bool = False) -> Piece:
    path = tmp_path / f"{name}.wav"
    audio = _speechlike(seconds, seed=len(name) + int(seconds * 10))
    write_wav(path, audio)
    return Piece(path, audio.frames, f"addr-{name}", title)


class TestLayout:
    def test_pauses_grid_and_padding(self, tmp_path: Path) -> None:
        pieces = [
            _piece(tmp_path, "t", 0.5, title=True),
            _piece(tmp_path, "a", 1.0),
            _piece(tmp_path, "b", 1.0),
        ]
        slots, total = chapter_layout(pieces)
        hop = watermark.HOP_SAMPLES
        assert all(slot.frame % hop == 0 for slot in slots)
        assert slots[0].frame >= round(Pauses().lead * RATE)
        # After a title the pause is longer than between paragraphs.
        after_title = slots[1].frame - slots[0].end
        between = slots[2].frame - slots[1].end
        assert after_title >= round(Pauses().after_title * RATE) > between
        assert between >= round(Pauses().between * RATE)
        assert total % PERIOD_FRAMES == 0
        assert total >= slots[-1].end + round(Pauses().tail * RATE)

    def test_address_changes_with_any_piece_or_the_mark(self, tmp_path: Path) -> None:
        pieces = [_piece(tmp_path, "a", 0.2), _piece(tmp_path, "b", 0.2)]
        base = chapter_address(pieces, mark=True)
        assert chapter_address(pieces, mark=True) == base
        assert chapter_address(pieces, mark=False) != base
        assert chapter_address(pieces[::-1], mark=True) != base
        changed = [pieces[0], Piece(pieces[1].path, pieces[1].frames, "other")]
        assert chapter_address(changed, mark=True) != base


class TestWriteChapter:
    def test_writes_the_padded_length(self, tmp_path: Path) -> None:
        pieces = [_piece(tmp_path, "a", 0.7), _piece(tmp_path, "b", 0.4)]
        destination = tmp_path / "out" / "chapter.wav"
        frames = write_chapter(destination, pieces, mark=False)
        with wave.open(str(destination), "rb") as handle:
            assert (handle.getnframes(), handle.getframerate()) == (frames, RATE)
        assert not list(destination.parent.glob(".*.part"))

    def test_the_mark_runs_unbroken_across_joined_chapters(
        self, tmp_path: Path
    ) -> None:
        one = tmp_path / "one.wav"
        two = tmp_path / "two.wav"
        write_chapter(one, [_piece(tmp_path, "a", 2.3)], mark=True)
        write_chapter(two, [_piece(tmp_path, "bb", 1.9)], mark=True)
        joined = np.concatenate([read_wav(one).samples, read_wav(two).samples])
        result = watermark.detect(AudioBuffer(samples=joined, sample_rate=RATE))
        assert result.detected, result.confidence

        unmarked = tmp_path / "plain.wav"
        write_chapter(unmarked, [_piece(tmp_path, "a", 2.3)], mark=False)
        assert not watermark.detect(read_wav(unmarked)).detected


class TestMetadata:
    def test_chapters_and_escaping(self) -> None:
        text = ffmetadata(
            "A = B; #1",
            "Ann\\Bo",
            [("One", RATE * 2), ("", RATE)],
        )
        assert text.startswith(";FFMETADATA1\n")
        assert "title=A \\= B\\; \\#1" in text
        assert "artist=Ann\\\\Bo" in text
        assert "START=0\nEND=2000\ntitle=One" in text
        assert "START=2000\nEND=3000\ntitle=Chapter 2" in text


class TestCommand:
    def test_concat_list_quotes(self) -> None:
        plain, quoted = Path("data") / "a.wav", Path("data") / "it's.wav"
        listing = concat_list([plain, quoted])
        escaped = str(quoted).replace("'", "'\\''")
        assert listing.splitlines() == [
            "ffconcat version 1.0",
            f"file '{plain}'",
            f"file '{escaped}'",
        ]
        assert "it'\\''s.wav" in listing

    @pytest.mark.parametrize("cover", [None, Path("cover.png")])
    def test_audiobook_command(self, cover: Path | None) -> None:
        tools = FfmpegTools(ffmpeg=Path("ffmpeg"), ffprobe=Path("ffprobe"))
        command = audiobook_command(
            Path("list.ffconcat"), Path("meta.txt"), Path("out.m4b"), tools, cover=cover
        )
        joined = " ".join(command)
        assert "-f concat -safe 0 -i list.ffconcat -i meta.txt" in joined
        assert "-map_metadata 1 -map_chapters 1" in joined
        assert "loudnorm=I=-18.0:TP=-1.5:LRA=11.0" in joined
        assert "-c:a aac -b:a 64k" in joined
        assert command[-3:] == ["-f", "ipod", "out.m4b"]
        assert ("attached_pic" in joined) is (cover is not None)
