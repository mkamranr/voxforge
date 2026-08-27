"""Local-agreement assembly of streaming partial transcripts.

Pure logic, so it gets the exhaustive treatment spec §10 asks for. The
behaviour that matters is not "does it produce the right text" -- any
concatenation does that -- but "does already-displayed text stay put". A
transcript that rewrites words the user has read is worse than a slower one.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from voxforge_core.asr.partials import (
    PartialAssembler,
    normalise_for_comparison,
    tokenise,
)


class TestTokenisation:
    def test_splits_on_whitespace(self) -> None:
        assert tokenise("one two  three") == ["one", "two", "three"]

    def test_preserves_tokens_verbatim(self) -> None:
        assert tokenise("Hello, world!") == ["Hello,", "world!"]

    def test_empty_input_yields_nothing(self) -> None:
        assert tokenise("   ") == []


class TestComparisonFolding:
    @pytest.mark.parametrize(
        ("a", "b"),
        [
            ("hello", "Hello"),
            ("hello", "hello,"),
            ("hello", "Hello."),
            ("WORLD", "world?"),
        ],
    )
    def test_case_and_punctuation_do_not_count_as_disagreement(
        self, a: str, b: str
    ) -> None:
        """Whisper rewrites punctuation and capitalisation constantly.

        Comparing raw tokens would read "hello" becoming "Hello," as the model
        changing its mind, and nothing would ever be committed.
        """
        assert normalise_for_comparison(a) == normalise_for_comparison(b)

    def test_different_words_still_disagree(self) -> None:
        assert normalise_for_comparison("hello") != normalise_for_comparison("hallo")

    def test_apostrophes_are_kept(self) -> None:
        # "cant" and "can't" are different words, and folding them together
        # would commit the wrong one.
        assert normalise_for_comparison("can't") != normalise_for_comparison("cant")


class TestLocalAgreement:
    def test_nothing_is_committed_from_a_single_hypothesis(self) -> None:
        """One hypothesis is a guess, not an agreement."""
        assembler = PartialAssembler()
        update = assembler.push("the quick brown")

        assert update.committed == ""
        assert update.tentative == "the quick brown"
        assert not update.advanced

    def test_agreement_between_two_hypotheses_commits(self) -> None:
        assembler = PartialAssembler()
        assembler.push("the quick")
        update = assembler.push("the quick brown")

        assert update.committed == "the quick"
        assert update.tentative == "brown"
        assert update.advanced

    def test_committed_text_never_changes(self) -> None:
        """The property the whole design exists for.

        Later hypotheses may revise their tail freely; anything already shown
        as committed must remain, byte for byte.
        """
        assembler = PartialAssembler()
        seen: list[str] = []
        for hypothesis in [
            "the quick",
            "the quick brown",
            "the quick brown fox",
            "the quick brown fox jumped",
            "the quick brown fox jumps over",
        ]:
            seen.append(assembler.push(hypothesis).committed)

        for earlier, later in pairwise(seen):
            assert later.startswith(earlier), f"{earlier!r} was rewritten as {later!r}"

    def test_a_revised_tail_is_not_committed(self) -> None:
        """The model changing its mind must not corrupt the transcript."""
        assembler = PartialAssembler()
        assembler.push("I scream")
        update = assembler.push("ice cream")

        # "I scream" and "ice cream" disagree at the first token, so nothing
        # is safe to commit.
        assert update.committed == ""

    def test_disagreement_after_a_prefix_commits_only_the_prefix(self) -> None:
        assembler = PartialAssembler()
        assembler.push("the cat sat")
        update = assembler.push("the cat stood")

        assert update.committed == "the cat"
        assert update.tentative == "stood"

    def test_punctuation_drift_does_not_block_commitment(self) -> None:
        assembler = PartialAssembler()
        assembler.push("hello there")
        update = assembler.push("Hello, there friend")

        assert update.committed != ""
        assert update.advanced

    def test_an_agreement_of_three_is_more_conservative(self) -> None:
        assembler = PartialAssembler(agreement=3)
        assembler.push("the quick")
        assert assembler.push("the quick brown").committed == ""
        assert assembler.push("the quick brown fox").committed == "the quick"


class TestWindowSlide:
    def test_a_window_that_drops_the_start_still_matches(self) -> None:
        """The case that makes this harder than a prefix comparison.

        A sliding window eventually drops the beginning of the recording, so a
        hypothesis starts partway through text that is already committed rather
        than at its start. Matching only on prefixes would treat the whole
        window as new and duplicate everything.
        """
        assembler = PartialAssembler()
        assembler.push("one two three")
        assembler.push("one two three four")
        assert assembler.committed_text == "one two three"

        # The window has slid: "one" has fallen out of the audio.
        assembler.push("two three four five")
        update = assembler.push("two three four five six")

        assert update.committed.startswith("one two three")
        assert "two three two three" not in update.committed

    def test_no_duplication_across_many_slides(self) -> None:
        assembler = PartialAssembler()
        words = [
            "alpha",
            "bravo",
            "charlie",
            "delta",
            "echo",
            "foxtrot",
            "golf",
            "hotel",
        ]

        for end in range(2, len(words) + 1):
            window = words[max(0, end - 4) : end]
            assembler.push(" ".join(window))

        final = assembler.finish().split()
        # Every word appears once, in order.
        assert final == words[: len(final)]
        assert len(final) == len(set(final))


class TestFinish:
    def test_finish_commits_the_uncommitted_tail(self) -> None:
        """When audio stops there is no more context coming.

        Holding text back for an agreement that will never arrive would simply
        discard the last few words.
        """
        assembler = PartialAssembler()
        assembler.push("the quick")
        assembler.push("the quick brown fox")

        assert assembler.finish() == "the quick brown fox"

    def test_finish_accepts_a_final_full_hypothesis(self) -> None:
        assembler = PartialAssembler()
        assembler.push("the quick")
        assembler.push("the quick brown")

        assert assembler.finish("the quick brown fox jumps") == (
            "the quick brown fox jumps"
        )

    def test_finish_on_an_empty_assembler_is_empty(self) -> None:
        assert PartialAssembler().finish() == ""

    def test_reset_clears_everything(self) -> None:
        assembler = PartialAssembler()
        assembler.push("one two")
        assembler.push("one two three")
        assembler.reset()

        assert assembler.committed_text == ""
        assert assembler.push("four five").committed == ""


class TestEdgeCases:
    def test_empty_hypotheses_are_harmless(self) -> None:
        assembler = PartialAssembler()
        assert assembler.push("").committed == ""
        assert assembler.push("").committed == ""
        assert assembler.finish() == ""

    def test_a_hypothesis_that_shrinks_does_not_lose_committed_text(self) -> None:
        # Whisper occasionally returns less than it did a moment ago, usually
        # after the voice-activity filter reclassifies a region as silence.
        assembler = PartialAssembler()
        assembler.push("one two three")
        assembler.push("one two three four")
        before = assembler.committed_text

        assembler.push("one two")

        assert assembler.committed_text == before

    def test_repeated_words_are_not_collapsed(self) -> None:
        # "very very good" is a real thing to say, and overlap matching must
        # not eat the repetition.
        assembler = PartialAssembler()
        assembler.push("very very")
        assembler.push("very very good")
        assert assembler.finish() == "very very good"

    def test_unicode_survives(self) -> None:
        assembler = PartialAssembler()
        assembler.push("مرحبا بالعالم")
        update = assembler.push("مرحبا بالعالم اليوم")
        assert update.committed == "مرحبا بالعالم"

    def test_display_joins_committed_and_tentative(self) -> None:
        assembler = PartialAssembler()
        assembler.push("one two")
        update = assembler.push("one two three")
        assert update.display == "one two three"
