"""prepare / render_one / store -- the pieces the staged M4 job runs.

Split from test_synthesis.py when that file reached the 400-line limit. The
division is real rather than arbitrary: those tests cover synthesize() as a
whole, these cover the seams it was decomposed into and the claim that the
composition is unchanged.

Fixtures come from conftest.py.
"""

from __future__ import annotations

import pytest

from voxforge_core.audio import detect, read_wav
from voxforge_core.synthesis import (
    SynthesisRequest,
    SynthesisService,
    WatermarkRequiredError,
)


class TestExtractedSeams:
    """prepare / render_one / store, the pieces the staged M4 job runs.

    They exist so the job and the one-shot call share one definition of what a
    request means. That is only true if the composition really is the whole of
    synthesize(), so these assert on the seams and on the composition, not just
    on the parts.
    """

    def test_prepare_resolves_without_rendering(
        self, service: SynthesisService, profile: str
    ) -> None:
        """Nothing is written and no engine is started until render_one."""
        plan = service.prepare(SynthesisRequest(profile_id=profile, text="Hello."))

        assert plan.profile.id == profile
        assert plan.model_path.is_file()
        assert plan.address
        assert plan.watermark is True
        # The engine is lazy; preparing must not have woken it.
        assert service._process is None

    def test_prepare_rejects_an_unmarked_request_with_no_reason(
        self, service: SynthesisService, profile: str
    ) -> None:
        """Spec §6.2, still enforced before any work happens."""
        with pytest.raises(WatermarkRequiredError):
            service.prepare(
                SynthesisRequest(profile_id=profile, text="Hello.", watermark=False)
            )

    def test_prepare_rejects_empty_text(
        self, service: SynthesisService, profile: str
    ) -> None:
        with pytest.raises(ValueError, match="empty text"):
            service.prepare(SynthesisRequest(profile_id=profile, text="   "))

    def test_the_address_matches_the_one_shot_path(
        self, service: SynthesisService, profile: str
    ) -> None:
        """A staged take must be addressable identically to a direct one.

        If these diverged, a job's checkpoint would never match a take the
        one-shot path had already produced, and M7's incremental re-dub would
        silently re-render everything.
        """
        request = SynthesisRequest(profile_id=profile, text="Hello there.")
        plan = service.prepare(request)
        take = service.synthesize(request)

        assert plan.address == take.content_hash

    def test_store_produces_the_same_take_as_synthesize(
        self, service: SynthesisService, profile: str
    ) -> None:
        """The composition is the whole of the one-shot path.

        Rendering once and storing by hand must give what synthesize() gives,
        or the extraction quietly changed behaviour for the staged job only --
        the kind of divergence that shows up as "it works from the UI but not
        from a job".
        """
        request = SynthesisRequest(profile_id=profile, text="Hello there.")
        plan = service.prepare(request)
        raw = service.render_one(plan, request.text)
        staged = service.store(plan, raw, request.text)

        direct = service.synthesize(request)

        assert staged.content_hash == direct.content_hash
        assert staged.watermark_scheme == direct.watermark_scheme
        assert staged.sample_rate == direct.sample_rate
        assert staged.duration_seconds == pytest.approx(direct.duration_seconds)
        assert staged.take_id != direct.take_id, "each take is its own row"

    def test_a_stored_take_is_watermarked_and_detectable(
        self, service: SynthesisService, profile: str
    ) -> None:
        """The guarantee has to survive the split, not just the tests of it."""
        plan = service.prepare(SynthesisRequest(profile_id=profile, text="Hello."))
        raw = service.render_one(plan, "Hello.")
        take = service.store(plan, raw, "Hello.")

        assert take.watermark_scheme == "voxforge-ss-v1"
        assert detect(read_wav(take.audio_path)).detected

    def test_render_one_can_be_called_per_sentence(
        self, service: SynthesisService, profile: str
    ) -> None:
        """What makes per-item checkpointing possible: the loop is the caller's."""
        plan = service.prepare(SynthesisRequest(profile_id=profile, text="A. B."))

        pieces = [service.render_one(plan, text) for text in ("First.", "Second.")]

        assert len(pieces) == 2
        assert all(piece.frames > 0 for piece in pieces)
        assert len({piece.sample_rate for piece in pieces}) == 1
