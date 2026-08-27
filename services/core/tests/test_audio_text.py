"""Sentence segmentation and provenance manifests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from voxforge_core.audio.provenance import (
    MANIFEST_SUFFIX,
    ProvenanceManifest,
    read_manifest,
    write_manifest,
)
from voxforge_core.audio.segmentation import MAX_SENTENCE_CHARS, split_sentences
from voxforge_core.consent import ConsentClass


class TestSegmentation:
    def test_splits_on_sentence_terminators(self) -> None:
        assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]

    def test_returns_nothing_for_empty_input(self) -> None:
        # Callers should not have to tell "no input" from "whitespace".
        assert split_sentences("") == []
        assert split_sentences("   \n\t ") == []

    def test_keeps_text_with_no_terminator(self) -> None:
        assert split_sentences("no full stop here") == ["no full stop here"]

    def test_collapses_internal_whitespace(self) -> None:
        assert split_sentences("A  b\n\nc.") == ["A b c."]

    @pytest.mark.parametrize(
        "text",
        [
            "Dr. Smith arrived.",
            "See fig. 4 for details.",
            "Roughly 5 approx. units remain.",
            "Meet at 9 a.m. tomorrow.",
        ],
    )
    def test_does_not_split_at_an_abbreviation(self, text: str) -> None:
        """A split here produces two fragments the engine reads with wrong prosody.

        "Dr." alone gets a falling terminal contour, which sounds broken.
        """
        assert split_sentences(text) == [text]

    def test_does_not_split_between_initials(self) -> None:
        assert split_sentences("J. R. R. Tolkien wrote it.") == [
            "J. R. R. Tolkien wrote it."
        ]

    def test_splits_after_a_closing_quote(self) -> None:
        result = split_sentences('He said "stop." Then he left.')
        assert len(result) == 2
        assert result[1] == "Then he left."

    def test_breaks_an_over_long_sentence(self) -> None:
        """Otherwise the first audio chunk waits for the whole run-on.

        Streaming exists to get sound out quickly; a 900-character "sentence"
        defeats it entirely.
        """
        long_text = ", ".join(["a clause of reasonable length"] * 20) + "."
        parts = split_sentences(long_text)
        assert len(parts) > 1
        assert all(len(part) <= MAX_SENTENCE_CHARS + 1 for part in parts)

    def test_prefers_a_clause_boundary_when_breaking(self) -> None:
        long_text = "x" * 100 + "; " + "y" * 100 + "; " + "z" * 100
        parts = split_sentences(long_text, limit=150)
        assert parts[0].endswith(";")

    def test_never_breaks_mid_word(self) -> None:
        long_text = " ".join(["word"] * 200)
        for part in split_sentences(long_text, limit=100):
            assert not part.startswith("ord")
            assert part == part.strip()

    def test_handles_a_single_unbroken_token(self) -> None:
        # No spaces and no punctuation: there is nowhere good to cut, and the
        # function must still terminate rather than recursing forever.
        parts = split_sentences("x" * 500, limit=100)
        assert len(parts) == 5

    def test_preserves_all_words(self) -> None:
        source = "First sentence here. Second one follows! And a third?"
        assert " ".join(split_sentences(source)).split() == source.split()


class TestProvenance:
    def manifest(self) -> ProvenanceManifest:
        return ProvenanceManifest(
            engine_id="piper",
            engine_voice_id="en_US-lessac-medium",
            model_hash="a" * 64,
            consent_class=ConsentClass.SYNTHETIC,
            consent_reference=None,
            watermark_scheme="voxforge-ss-v1",
            watermark_disabled_reason=None,
            created_at=datetime(2026, 3, 4, 10, 0, tzinfo=UTC),
            sample_rate=22050,
            duration_seconds=5.361,
            application_version="0.1.0",
        )

    def test_records_everything_section_6_4_asks_for(self) -> None:
        data = self.manifest().to_dict()
        assert data["generator"]["engine"] == "piper"  # type: ignore[index]
        assert data["generator"]["model_hash"] == "a" * 64  # type: ignore[index]
        assert data["consent"]["class"] == "synthetic"  # type: ignore[index]
        assert data["watermark"]["present"] is True  # type: ignore[index]
        assert "2026-03-04" in str(data["created_at"])

    def test_consent_is_written_as_a_readable_value(self) -> None:
        # Not "SYNTHETIC". Section 6.1 requires consent to be surfaced in
        # exports, and an export is read by people.
        assert self.manifest().to_dict()["consent"]["class"] == "synthetic"  # type: ignore[index]

    def test_carries_its_own_disclaimer(self) -> None:
        """The manifest travels separately from this codebase.

        A file that turns up on its own should still say that it is unsigned
        and that its absence proves nothing -- otherwise it reads as a
        credential, which it is not.
        """
        disclaimer = str(self.manifest().to_dict()["disclaimer"])
        assert "unsigned" in disclaimer
        assert "absence does not prove" in disclaimer
        assert "watermark" in disclaimer

    def test_records_a_disabled_watermark_and_why(self) -> None:
        from dataclasses import replace

        manifest = replace(
            self.manifest(),
            watermark_scheme=None,
            watermark_disabled_reason="user confirmed at 2026-03-04T10:00Z",
        )
        data = manifest.to_dict()
        assert data["watermark"]["present"] is False  # type: ignore[index]
        assert "user confirmed" in str(data["watermark"]["disabled_reason"])  # type: ignore[index]

    def test_round_trips_through_disk(self, tmp_path: Path) -> None:
        audio = tmp_path / "take.wav"
        audio.write_bytes(b"")
        path = write_manifest(audio, self.manifest())

        assert path.name == f"take.wav{MANIFEST_SUFFIX}"
        loaded = read_manifest(audio)
        assert loaded is not None
        assert loaded["generator"]["voice"] == "en_US-lessac-medium"  # type: ignore[index]

    def test_absent_manifest_reads_as_none(self, tmp_path: Path) -> None:
        assert read_manifest(tmp_path / "nothing.wav") is None

    def test_unknown_fields_survive_reading(self, tmp_path: Path) -> None:
        """A manifest from a future version may carry fields this one lacks.

        Discarding them while reading would be worse than passing them on.
        """
        audio = tmp_path / "take.wav"
        audio.write_bytes(b"")
        write_manifest(audio, self.manifest())
        path = audio.with_name(audio.name + MANIFEST_SUFFIX)
        import json

        data = json.loads(path.read_text())
        data["future_field"] = {"something": "new"}
        path.write_text(json.dumps(data))

        loaded = read_manifest(audio)
        assert loaded is not None
        assert loaded["future_field"] == {"something": "new"}
