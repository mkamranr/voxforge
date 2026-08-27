"""The synthesis pipeline: engine, watermark, storage, bookkeeping.

Driven by a stub engine rather than Piper. The orchestration is what is under
test, and using the real engine would make every case depend on a 60 MB
download and two seconds of model load to exercise logic that has nothing to do
with audio quality. Real Piper is exercised once, in the integration test.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.addressing import content_address
from voxforge_core.audio import detect, read_wav
from voxforge_core.audio.provenance import read_manifest
from voxforge_core.db import VoiceProfile, session_scope
from voxforge_core.db.models import Take
from voxforge_core.models.catalog import CATALOG, ModelSpec
from voxforge_core.synthesis import (
    SynthesisRequest,
    SynthesisService,
    WatermarkRequiredError,
)

FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"
SPEC: ModelSpec = CATALOG[0]


class TestContentAddressing:
    def test_is_stable_for_identical_input(self) -> None:
        args = {"text": "hello", "engine_id": "piper", "engine_voice_id": "v"}
        assert content_address(**args) == content_address(**args)  # type: ignore[arg-type]

    def test_ignores_settings_key_order(self) -> None:
        first = content_address(
            text="a", engine_id="e", engine_voice_id="v", settings={"x": 1, "y": 2}
        )
        second = content_address(
            text="a", engine_id="e", engine_voice_id="v", settings={"y": 2, "x": 1}
        )
        assert first == second

    def test_ignores_surrounding_whitespace(self) -> None:
        # Trailing whitespace does not change speech, so it must not force a
        # re-render in M6's incremental path.
        assert content_address(
            text="  hello  ", engine_id="e", engine_voice_id="v"
        ) == content_address(text="hello", engine_id="e", engine_voice_id="v")

    @pytest.mark.parametrize(
        "changed",
        [
            {"text": "different"},
            {"engine_id": "other"},
            {"engine_voice_id": "other"},
            {"settings": {"length_scale": 1.2}},
            {"scheme_version": 2},
        ],
    )
    def test_changes_when_anything_relevant_changes(self, changed: dict) -> None:
        """Everything in the address must actually affect it.

        A field included in the payload but not reflected in the hash would
        make M6 reuse audio that no longer matches its key.
        """
        base = {"text": "hello", "engine_id": "piper", "engine_voice_id": "v"}
        assert content_address(**base) != content_address(**{**base, **changed})  # type: ignore[arg-type]


class TestSynthesis:
    def test_produces_audio_and_records_a_take(
        self, service: SynthesisService, profile: str, db: DbEngine
    ) -> None:
        take = service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))

        assert take.audio_path.is_file()
        assert take.duration_seconds > 0
        with session_scope(db) as session:
            assert session.get(Take, take.take_id) is not None

    def test_the_audio_is_watermarked(
        self, service: SynthesisService, profile: str
    ) -> None:
        """Spec section 6.2, enforced at runtime rather than by convention."""
        take = service.synthesize(
            SynthesisRequest(profile_id=profile, text="A reasonably long sentence.")
        )
        assert take.watermark_scheme == "voxforge-ss-v1"
        assert detect(read_wav(take.audio_path)).detected

    def test_a_provenance_manifest_is_written(
        self, service: SynthesisService, profile: str
    ) -> None:
        take = service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))
        manifest = read_manifest(take.audio_path)

        assert manifest is not None
        assert manifest["consent"]["class"] == "licensed"  # type: ignore[index]
        assert manifest["watermark"]["present"] is True  # type: ignore[index]

    def test_the_manifest_carries_the_consent_reference(
        self, service: SynthesisService, profile: str
    ) -> None:
        # Section 6.1: the consent record is surfaced in exports, not merely
        # stored.
        take = service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))
        manifest = read_manifest(take.audio_path)
        assert manifest is not None
        assert "Blizzard" in str(manifest["consent"]["reference"])  # type: ignore[index]

    def test_disabling_the_watermark_without_a_reason_is_refused(
        self, service: SynthesisService, profile: str
    ) -> None:
        """The invariant, checked before any work happens.

        Neither silently marking nor silently not marking is acceptable: both
        turn a policy into a guess.
        """
        with pytest.raises(WatermarkRequiredError, match="explicit reason"):
            service.synthesize(
                SynthesisRequest(profile_id=profile, text="Hello.", watermark=False)
            )

    @pytest.mark.parametrize("reason", ["", "   "])
    def test_a_blank_reason_does_not_count(
        self, service: SynthesisService, profile: str, reason: str
    ) -> None:
        with pytest.raises(WatermarkRequiredError):
            service.synthesize(
                SynthesisRequest(
                    profile_id=profile,
                    text="Hello.",
                    watermark=False,
                    watermark_disabled_reason=reason,
                )
            )

    def test_an_explicit_reason_is_recorded_with_the_take(
        self, service: SynthesisService, profile: str, db: DbEngine
    ) -> None:
        take = service.synthesize(
            SynthesisRequest(
                profile_id=profile,
                text="Hello.",
                watermark=False,
                watermark_disabled_reason="user confirmed for an accessibility test",
            )
        )

        assert take.watermark_scheme is None
        with session_scope(db) as session:
            row = session.get(Take, take.take_id)
            assert row is not None
            assert "accessibility" in (row.watermark_disabled_reason or "")

    def test_empty_text_is_refused(
        self, service: SynthesisService, profile: str
    ) -> None:
        with pytest.raises(ValueError, match="empty text"):
            service.synthesize(SynthesisRequest(profile_id=profile, text="   "))

    def test_an_unknown_profile_is_reported_clearly(
        self, service: SynthesisService
    ) -> None:
        with pytest.raises(LookupError, match="no voice profile"):
            service.synthesize(SynthesisRequest(profile_id="nope", text="Hello."))

    def test_the_same_text_addresses_identically_across_takes(
        self, service: SynthesisService, profile: str
    ) -> None:
        """Two renders of the same request share a content address.

        This is what M6's incremental re-dub keys off. The take ids differ
        because history is non-destructive.
        """
        first = service.synthesize(SynthesisRequest(profile_id=profile, text="Same."))
        second = service.synthesize(SynthesisRequest(profile_id=profile, text="Same."))

        assert first.content_hash == second.content_hash
        assert first.take_id != second.take_id

    def test_takes_are_never_overwritten(
        self, service: SynthesisService, profile: str, db: DbEngine
    ) -> None:
        service.synthesize(SynthesisRequest(profile_id=profile, text="One."))
        service.synthesize(SynthesisRequest(profile_id=profile, text="One."))

        assert len(service.takes_for(profile)) == 2

    def test_settings_reach_the_engine_and_change_the_address(
        self, service: SynthesisService, profile: str, db: DbEngine
    ) -> None:
        first = service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))

        with session_scope(db) as session:
            record = session.get(VoiceProfile, profile)
            assert record is not None
            record.settings_json = json.dumps({"length_scale": 1.4})

        second = service.synthesize(SynthesisRequest(profile_id=profile, text="Hello."))
        assert first.content_hash != second.content_hash


class TestStreaming:
    def test_yields_one_chunk_per_sentence(
        self, service: SynthesisService, profile: str
    ) -> None:
        chunks = list(
            service.stream(
                SynthesisRequest(
                    profile_id=profile, text="First one. Second one. Third one."
                )
            )
        )
        assert [chunk.index for chunk in chunks] == [0, 1, 2]
        assert all(chunk.total == 3 for chunk in chunks)

    def test_every_chunk_is_watermarked_individually(
        self, service: SynthesisService, profile: str
    ) -> None:
        """Not just the concatenation.

        A listener who stops halfway still received marked audio, which is the
        point of marking by default.
        """
        chunks = list(
            service.stream(
                SynthesisRequest(
                    profile_id=profile,
                    text=(
                        "This is a reasonably long first sentence for detection. "
                        "And here is a reasonably long second one to match it."
                    ),
                )
            )
        )
        assert len(chunks) == 2
        for chunk in chunks:
            assert detect(chunk.audio).detected, f"chunk {chunk.index} is unmarked"

    def test_empty_text_yields_nothing(
        self, service: SynthesisService, profile: str
    ) -> None:
        assert (
            list(service.stream(SynthesisRequest(profile_id=profile, text="  "))) == []
        )

    def test_elapsed_time_increases(
        self, service: SynthesisService, profile: str
    ) -> None:
        chunks = list(
            service.stream(
                SynthesisRequest(profile_id=profile, text="One. Two. Three.")
            )
        )
        times = [chunk.elapsed_seconds for chunk in chunks]
        assert times == sorted(times)
