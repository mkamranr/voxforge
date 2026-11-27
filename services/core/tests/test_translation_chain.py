"""The translate / reflect / adapt chain from ADR-019.

The chain is an upgrade over the offline path, never a dependency of it. Most
of these tests are about that distinction: what happens with no reviewer
configured, and what happens when a configured one fails halfway through a dub.
"""

from __future__ import annotations

import pytest

from voxforge_core.translation.chain import (
    Translation,
    translate_segment,
)


class StubTranslator:
    """The local NMT engine: always available, never clever."""

    def __init__(self, output: str = "Der erste Satz.") -> None:
        """Always return ``output``, and remember what was asked."""
        self.output = output
        self.calls: list[tuple[str, str | None, str]] = []

    def translate(self, text: str, source: str | None, target: str) -> str:
        self.calls.append((text, source, target))
        return self.output


class StubReviewer:
    """The optional endpoint: better, and allowed to fail."""

    def __init__(
        self,
        critique: str = "Too literal; 'Satz' reads as clause, not sentence.",
        adapted: str = "Der erste Satz endet hier.",
        fail_on: str | None = None,
    ) -> None:
        """Return canned passes, failing on ``fail_on`` if set."""
        self._critique = critique
        self._adapted = adapted
        self.fail_on = fail_on
        self.calls: list[str] = []

    def critique(self, source: str, literal: str, target: str) -> str:
        self.calls.append("critique")
        if self.fail_on == "critique":
            raise RuntimeError("endpoint unreachable")
        return self._critique

    def adapt(
        self,
        source: str,
        literal: str,
        critique: str,
        target: str,
        max_chars: int | None,
        tone: str | None = None,
    ) -> str:
        self.calls.append("adapt")
        if self.fail_on == "adapt":
            raise RuntimeError("endpoint unreachable")
        return self._adapted


class TestOfflinePath:
    def test_uses_the_local_engine_with_no_reviewer(self) -> None:
        translator = StubTranslator()
        result = translate_segment("The first sentence.", "en", "de", translator)
        assert result.literal == "Der erste Satz."
        assert result.final == "Der erste Satz."

    def test_reports_that_no_chain_ran(self) -> None:
        """The review UI must say 'not available', not show an empty critique.

        An empty critique claims the model had nothing to say. An absent one
        says the pass never ran. Those are different and the UI shows both.
        """
        result = translate_segment("Hi.", "en", "de", StubTranslator())
        assert result.used_chain is False
        assert result.critique is None
        assert result.adapted is None

    def test_passes_the_languages_through(self) -> None:
        translator = StubTranslator()
        translate_segment("Hi.", "en", "de", translator)
        assert translator.calls == [("Hi.", "en", "de")]

    def test_a_detected_source_language_may_be_none(self) -> None:
        translator = StubTranslator()
        translate_segment("Hi.", None, "de", translator)
        assert translator.calls[0][1] is None


class TestTheChain:
    def test_runs_all_three_passes(self) -> None:
        reviewer = StubReviewer()
        result = translate_segment(
            "The first sentence ends here.", "en", "de", StubTranslator(), reviewer
        )
        assert reviewer.calls == ["critique", "adapt"]
        assert result.used_chain is True

    def test_the_adapted_text_is_the_final_one(self) -> None:
        result = translate_segment("x", "en", "de", StubTranslator(), StubReviewer())
        assert result.final == "Der erste Satz endet hier."

    def test_all_three_versions_are_kept(self) -> None:
        """The three-column UI shows source, literal and adapted together."""
        result = translate_segment("x", "en", "de", StubTranslator(), StubReviewer())
        assert result.literal == "Der erste Satz."
        assert result.critique
        assert result.adapted == "Der erste Satz endet hier."

    def test_a_character_budget_reaches_the_adapt_pass(self) -> None:
        """Carry the length constraint into the adapt pass.

        Spec §3 translates with a constraint so the line still fits its shot
        after synthesis.
        """
        seen: dict[str, int | None] = {}

        class Recording(StubReviewer):
            def adapt(
                self,
                source: str,
                literal: str,
                critique: str,
                target: str,
                max_chars: int | None,
                tone: str | None = None,
            ) -> str:
                seen["max_chars"] = max_chars
                return "ok"

        translate_segment("x", "en", "de", StubTranslator(), Recording(), max_chars=42)
        assert seen["max_chars"] == 42


class TestWhenTheEndpointFails:
    def test_a_failed_critique_falls_back_to_the_literal(self) -> None:
        """Keep the dub alive when a remote endpoint blinks.

        Forty minutes of pipeline is too much to lose to one HTTP error on an
        optional quality pass.
        """
        result = translate_segment(
            "x", "en", "de", StubTranslator(), StubReviewer(fail_on="critique")
        )
        assert result.final == "Der erste Satz."
        assert result.used_chain is False

    def test_a_failed_adapt_also_falls_back(self) -> None:
        result = translate_segment(
            "x", "en", "de", StubTranslator(), StubReviewer(fail_on="adapt")
        )
        assert result.final == "Der erste Satz."
        assert result.used_chain is False

    def test_the_failure_is_recorded_not_silent(self) -> None:
        """Record the degradation rather than hiding it.

        Silently worse output is how a user ends up mistrusting all of it, so
        the row says which pass produced the text.
        """
        result = translate_segment(
            "x", "en", "de", StubTranslator(), StubReviewer(fail_on="critique")
        )
        assert result.chain_error is not None
        assert "unreachable" in result.chain_error

    def test_a_failing_local_engine_is_fatal(self) -> None:
        """There is no fallback below the offline path."""

        class Broken:
            def translate(self, text: str, source: str | None, target: str) -> str:
                raise RuntimeError("model not installed")

        with pytest.raises(RuntimeError, match="model not installed"):
            translate_segment("x", "en", "de", Broken())


class TestTranslationType:
    def test_final_prefers_adapted_over_literal(self) -> None:
        assert Translation(literal="a", adapted="b").final == "b"

    def test_final_is_the_literal_when_there_is_no_adaptation(self) -> None:
        assert Translation(literal="a").final == "a"
