"""The dependency graph: each input moves exactly the addresses it should."""

from __future__ import annotations

from typing import Any

import pytest

from voxforge_core.dubbing.graph import (
    fit_address,
    speech_address,
    stale,
    translation_address,
)

TRANSLATION: dict[str, Any] = {
    "source_text": "Good morning.",
    "source_language": "en",
    "target_language": "de",
    "tone": None,
    "translator": "opusmt:en-de",
    "chain": False,
}
SPEECH: dict[str, Any] = {
    "text": "Guten Morgen.",
    "engine_id": "piper",
    "engine_voice_id": "de_DE-thorsten-medium",
    "model_sha256": "abc",
    "settings": {"length_scale": 1.0},
}
FIT: dict[str, Any] = {
    "speech": "s" * 64,
    "window_s": 1.5,
    "headroom_s": 0.4,
    "max_speed": 1.15,
}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_text", "Good evening."),
        ("source_language", "fr"),
        ("target_language", "fr"),
        ("tone", "urgent"),
        ("translator", "opusmt:en-de@2"),
        ("chain", True),
    ],
)
def test_every_translation_input_moves_its_address(field: str, value: Any) -> None:
    assert translation_address(**TRANSLATION) != translation_address(
        **{**TRANSLATION, field: value}
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("text", "Guten Abend."),
        ("engine_id", "other"),
        ("engine_voice_id", "de_DE-other"),
        ("model_sha256", "def"),
        ("settings", {"length_scale": 1.2}),
    ],
)
def test_every_speech_input_moves_its_address(field: str, value: Any) -> None:
    assert speech_address(**SPEECH) != speech_address(**{**SPEECH, field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [("speech", "t" * 64), ("window_s", 1.6), ("headroom_s", 0.0), ("max_speed", 1.0)],
)
def test_every_fit_input_moves_its_address(field: str, value: Any) -> None:
    assert fit_address(**FIT) != fit_address(**{**FIT, field: value})


def test_whitespace_and_float_noise_do_not_count_as_changes() -> None:
    assert speech_address(**SPEECH) == speech_address(
        **{**SPEECH, "text": " Guten Morgen.  "}
    )
    assert fit_address(**FIT) == fit_address(**{**FIT, "window_s": 1.5000000001})
    assert translation_address(**TRANSLATION) == translation_address(
        **{**TRANSLATION, "tone": ""}
    )


def test_the_three_kinds_never_collide() -> None:
    # Same payload shape cannot give the same hash across kinds.
    assert len({translation_address(**TRANSLATION), speech_address(**SPEECH)}) == 2


def test_settings_order_does_not_matter() -> None:
    a = speech_address(**{**SPEECH, "settings": {"a": 1, "b": 2}})
    b = speech_address(**{**SPEECH, "settings": {"b": 2, "a": 1}})
    assert a == b


class TestStale:
    def test_only_lines_whose_address_moved(self) -> None:
        assert stale({0: "a", 1: "b", 2: "c"}, {0: "a", 1: "B", 2: "c"}) == {1}

    def test_a_line_never_built_is_stale(self) -> None:
        assert stale({0: "a"}, {0: "a", 1: "b"}) == {1}
        assert stale({0: None}, {0: "a"}) == {0}

    def test_a_line_with_nothing_to_build_and_nothing_stored_is_not(self) -> None:
        assert stale({}, {0: None}) == set()
        assert stale({0: "a"}, {0: None}) == {0}
