"""Direction notes compile to settings, offline or through the endpoint."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from voxforge_core.directing import Direction, compile_note, compile_rules
from voxforge_core.directing.compiled import LENGTH_SCALE_RANGE


class TestRules:
    def test_slower_lengthens_and_forbids_compression(self) -> None:
        direction = compile_rules("slower")
        assert direction.length_scale == pytest.approx(1.15)
        assert direction.rate == 1.0
        assert direction.applied == ["slower"]
        assert direction.compiler == "rules"

    def test_an_intensifier_scales_the_next_word(self) -> None:
        assert compile_rules("a bit slower").length_scale == pytest.approx(1.075)
        assert compile_rules("much slower").length_scale == pytest.approx(1.225)
        assert compile_rules("a bit slower").applied == ["a bit slower"]

    def test_words_combine_and_tones_collect(self) -> None:
        direction = compile_rules("Make this urgent, and loud!")
        assert direction.tone == "urgent, loud"
        assert direction.noise_scale == pytest.approx(0.8)
        assert direction.length_scale == pytest.approx(0.9)
        assert direction.rate is None

    def test_unknown_words_are_reported_not_dropped(self) -> None:
        direction = compile_rules("sound sarcastic and slower")
        assert direction.ignored == ["sarcastic"]
        assert direction.applied == ["slower"]

    def test_a_note_it_cannot_use_keeps_only_the_instruction(self) -> None:
        direction = compile_rules("plus sarcastique")
        assert direction.length_scale is None
        assert direction.tone is None
        assert direction.applied == []
        assert direction.ignored == ["plus", "sarcastique"]
        assert direction.instruct == "plus sarcastique"

    def test_it_is_deterministic(self) -> None:
        assert compile_rules("calm, a little slower") == compile_rules(
            "calm, a little slower"
        )

    def test_numbers_stay_in_range_however_many_words_stack(self) -> None:
        direction = compile_rules("very slower very slower very slower very slower")
        assert direction.length_scale == LENGTH_SCALE_RANGE[1]


class TestDirection:
    def test_round_trips_through_its_stored_form(self) -> None:
        direction = compile_rules("calm and slower")
        assert Direction.from_mapping(json.loads(direction.to_json())) == direction

    def test_clamps_whatever_it_is_given(self) -> None:
        direction = Direction(length_scale=9.0, noise_scale=-1.0, rate=3.0)
        assert direction.length_scale == 1.5
        assert direction.noise_scale == 0.3
        assert direction.rate == pytest.approx(1.15)


class TestEndpoint:
    def _chat(
        self, reply: str, calls: list[object]
    ) -> Callable[[list[dict[str, str]]], str]:
        def chat(messages: list[dict[str, str]]) -> str:
            calls.append(messages)
            return reply

        return chat

    def test_a_valid_reply_is_used_and_clamped(self, tmp_path: Path) -> None:
        calls: list[object] = []
        reply = (
            '```json\n{"tone": "warm", "length_scale": 4, "instruct": "Warmly."}\n```'
        )
        direction = compile_note(
            "warmer", "de", chat=self._chat(reply, calls), cache_dir=tmp_path
        )
        assert direction.compiler == "endpoint"
        assert direction.tone == "warm"
        assert direction.length_scale == 1.5
        assert direction.instruct == "Warmly."
        assert "de" in str(calls[0])

    def test_the_same_note_is_sent_once(self, tmp_path: Path) -> None:
        calls: list[object] = []
        chat = self._chat('{"tone": "warm"}', calls)
        first = compile_note("warmer", "de", chat=chat, cache_dir=tmp_path)
        second = compile_note("warmer", "de", chat=chat, cache_dir=tmp_path)
        assert first == second
        assert len(calls) == 1
        compile_note("warmer", "fr", chat=chat, cache_dir=tmp_path)
        assert len(calls) == 2

    @pytest.mark.parametrize(
        "reply", ["not json", "[1, 2]", '{"tone": 5}', "{}", '{"length_scale": true}']
    )
    def test_an_unusable_reply_falls_back_to_the_rules(
        self, reply: str, tmp_path: Path
    ) -> None:
        direction = compile_note(
            "slower", "de", chat=self._chat(reply, []), cache_dir=tmp_path
        )
        assert direction.compiler == "rules"
        assert direction.length_scale == pytest.approx(1.15)
        assert list(tmp_path.iterdir()) == []

    def test_an_unreachable_endpoint_falls_back_to_the_rules(self) -> None:
        def chat(_messages: list[dict[str, str]]) -> str:
            raise TimeoutError("timed out")

        direction = compile_note("slower", "de", chat=chat, cache_dir=None)
        assert direction.compiler == "rules"

    def test_without_an_endpoint_the_rules_compile_it(self) -> None:
        assert (
            compile_note("slower", "de", chat=None, cache_dir=None).compiler == "rules"
        )
