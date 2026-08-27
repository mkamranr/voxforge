"""Rules-based cleanup and the endpoint client.

Cleanup runs on the user's own words, so the property under test throughout is
that it never destroys them. A tidying step that can eat a sentence is worse
than no tidying at all.
"""

from __future__ import annotations

import httpx2 as httpx
import pytest

from voxforge_core.cleanup.client import (
    CleanupEndpointConfig,
    clean_via_endpoint,
    discover_local_servers,
)
from voxforge_core.cleanup.rules import CleanupRules, apply_rules


class TestFillerRemoval:
    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("um, so we should ship", "So we should ship"),
            ("I think uh we should", "I think we should"),
            ("erm hello", "Hello"),
            ("that is, hmm, tricky", "That is, tricky"),
        ],
    )
    def test_removes_standalone_fillers(self, source: str, expected: str) -> None:
        assert apply_rules(source).text == expected

    @pytest.mark.parametrize(
        "source",
        [
            "the drummer is a good drummer",
            "I like this a lot",
            "so be it",
            "we came, we saw",
        ],
    )
    def test_leaves_real_words_alone(self, source: str) -> None:
        """The over-reach that makes people switch cleanup off.

        "like" and "so" are filler far less often than they are words, which
        is exactly why they are not in the default list.
        """
        assert apply_rules(source).text.casefold() == source.casefold()

    def test_does_not_eat_words_containing_a_filler(self) -> None:
        # "umbrella" begins with "um" and "summer" contains it.
        assert apply_rules("the umbrella in summer").text == "The umbrella in summer"

    def test_counts_what_it_removed(self) -> None:
        # The UI says what happened rather than presenting silently altered text.
        assert apply_rules("um yes uh no").changes["fillers_removed"] == 2

    def test_can_be_turned_off(self) -> None:
        rules = CleanupRules(remove_fillers=False, recapitalise_sentences=False)
        assert apply_rules("um yes", rules).text == "um yes"


class TestNeverLosesText:
    def test_text_that_is_entirely_filler_is_returned_unchanged(self) -> None:
        """The property that matters most.

        A recording of someone hesitating is still a recording. Returning an
        empty string would delete it.
        """
        result = apply_rules("um um um")
        assert result.text == "um um um"
        assert result.changes == {"reverted_empty_result": 1}

    def test_empty_input_stays_empty(self) -> None:
        assert apply_rules("").text == ""

    def test_whitespace_only_input_is_harmless(self) -> None:
        assert apply_rules("   \n  ").text.strip() == ""

    @pytest.mark.parametrize(
        "source",
        [
            "Hello world.",
            "مرحبا بالعالم",
            "Grüße aus München",
            "第一句。第二句。",
            "emoji 🎙 survive",
        ],
    )
    def test_content_survives_a_clean_pass(self, source: str) -> None:
        # Non-Latin text has no fillers to remove and must come back intact.
        assert source.split()[-1] in apply_rules(source).text


class TestRecapitalisation:
    def test_capitalises_after_a_full_stop(self) -> None:
        assert apply_rules("one thing. another thing").text == (
            "One thing. Another thing"
        )

    def test_does_not_capitalise_after_an_abbreviation(self) -> None:
        """The bug this caught during development.

        "9 a.m. tomorrow" became "9 a.m. Tomorrow" -- a full stop that ends a
        word, not a sentence. Fixed by reusing the sentence splitter's
        abbreviation list rather than keeping a second one here.
        """
        assert apply_rules("the meeting is at 9 a.m. tomorrow").text == (
            "The meeting is at 9 a.m. tomorrow"
        )

    @pytest.mark.parametrize(
        ("source", "expected"),
        [
            ("see fig. 4 for details", "See fig. 4 for details"),
            ("Dr. smith arrived", "Dr. smith arrived"),
            ("contact inc. today", "Contact inc. today"),
            ("meet at 3 p.m. sharp", "Meet at 3 p.m. sharp"),
        ],
    )
    def test_other_abbreviations_too(self, source: str, expected: str) -> None:
        # Asserted against the exact output rather than a property. An earlier
        # version checked "the next character is lowercase", which a digit
        # fails for reasons that have nothing to do with the rule under test.
        assert apply_rules(source).text == expected


class TestReplacements:
    def test_replaces_whole_words(self) -> None:
        rules = CleanupRules(replacements={"voxforge": "VoxForge"})
        assert apply_rules("welcome to voxforge", rules).text == "Welcome to VoxForge"

    def test_does_not_replace_inside_a_word(self) -> None:
        # A substring replace would mangle "voxforged" into "VoxForged".
        rules = CleanupRules(replacements={"vox": "VOX"}, recapitalise_sentences=False)
        assert apply_rules("voxforge", rules).text == "voxforge"

    def test_counts_replacements(self) -> None:
        rules = CleanupRules(replacements={"cat": "dog"})
        assert apply_rules("cat and cat", rules).changes["replacements"] == 2


class TestRepeats:
    def test_collapsing_is_off_by_default(self) -> None:
        """Legitimate repetition exists.

        "had had" and "that that" are grammatical, and a transcript that
        silently drops a word the speaker said is worse than a clumsy one.
        """
        assert "the the" in apply_rules("the the cat").text.casefold()

    def test_can_be_enabled(self) -> None:
        rules = CleanupRules(collapse_repeats=True, recapitalise_sentences=False)
        assert apply_rules("the the cat", rules).text == "the cat"


class TestWhitespace:
    def test_removes_space_before_punctuation(self) -> None:
        assert apply_rules("hello , world .").text == "Hello, world."

    def test_collapses_runs_of_spaces(self) -> None:
        assert apply_rules("a    b").text == "A b"

    def test_collapses_duplicated_punctuation(self) -> None:
        assert apply_rules("what??").text == "What?"

    def test_preserves_paragraph_breaks(self) -> None:
        assert "\n\n" in apply_rules("one.\n\ntwo.").text


class TestEndpointClient:
    CONFIG = CleanupEndpointConfig(
        base_url="http://127.0.0.1:11434/v1", model="llama3", api_key="sk-secret-key-1"
    )

    def respond(self, handler: object) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]

    def test_returns_the_cleaned_text(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Cleaned up."}}]},
            )

        with self.respond(handler) as client:
            result = clean_via_endpoint("um cleaned up", self.CONFIG, client=client)

        assert result.applied
        assert result.text == "Cleaned up."

    def test_sends_the_key_as_a_bearer_token(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers.get("Authorization", ""))
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "x"}}]}
            )

        with self.respond(handler) as client:
            clean_via_endpoint("text", self.CONFIG, client=client)

        assert seen == ["Bearer sk-secret-key-1"]

    def test_omits_authorization_when_there_is_no_key(self) -> None:
        # Ollama does not use one, and sending an empty bearer token is worse
        # than sending nothing.
        seen: list[bool] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append("Authorization" in request.headers)
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "x"}}]}
            )

        config = CleanupEndpointConfig(base_url="http://127.0.0.1:11434/v1", model="m")
        with self.respond(handler) as client:
            clean_via_endpoint("text", config, client=client)

        assert seen == [False]

    @pytest.mark.parametrize(
        ("name", "handler"),
        [
            ("http error", lambda _r: httpx.Response(500)),
            ("empty choices", lambda _r: httpx.Response(200, json={"choices": []})),
            ("no content", lambda _r: httpx.Response(200, json={"choices": [{}]})),
            (
                "blank content",
                lambda _r: httpx.Response(
                    200, json={"choices": [{"message": {"content": "   "}}]}
                ),
            ),
            ("garbage body", lambda _r: httpx.Response(200, content=b"not json")),
        ],
    )
    def test_every_failure_returns_the_original(
        self, name: str, handler: object
    ) -> None:
        """ADR-014's hard requirement.

        Cleanup is optional post-processing. Losing a transcript to it -- for
        any reason -- is not a trade worth making, so every path returns the
        input.
        """
        with self.respond(handler) as client:
            result = clean_via_endpoint("the original text", self.CONFIG, client=client)

        assert result.text == "the original text", name
        assert not result.applied
        assert result.error

    def test_a_network_failure_returns_the_original(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        with self.respond(handler) as client:
            result = clean_via_endpoint("keep me", self.CONFIG, client=client)

        assert result.text == "keep me"
        assert result.error is not None

    def test_the_key_never_appears_in_an_error(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("failed talking to sk-secret-key-1")

        with self.respond(handler) as client:
            result = clean_via_endpoint("text", self.CONFIG, client=client)

        assert "sk-secret-key-1" not in (result.error or "")
        assert "redacted" in (result.error or "")

    def test_empty_input_is_not_sent_anywhere(self) -> None:
        called: list[int] = []

        def handler(_request: httpx.Request) -> httpx.Response:
            called.append(1)
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "x"}}]}
            )

        with self.respond(handler) as client:
            clean_via_endpoint("   ", self.CONFIG, client=client)

        assert called == []

    def test_requests_a_deterministic_response(self) -> None:
        # A cleanup pass returning something different each run is impossible
        # to trust or to test.
        seen: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            import json as jsonlib

            seen.append(jsonlib.loads(request.content)["temperature"])
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "x"}}]}
            )

        with self.respond(handler) as client:
            clean_via_endpoint("text", self.CONFIG, client=client)

        assert seen == [0.0]


class TestDiscovery:
    def test_finds_a_running_local_server(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "11434" in str(request.url):
                return httpx.Response(200, json={"data": [{"id": "llama3"}]})
            raise httpx.ConnectError("nothing here")

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            found = discover_local_servers(client=client)

        assert [(name, models) for name, _url, models in found] == [
            ("Ollama", ["llama3"])
        ]

    def test_absent_servers_are_simply_absent(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("nothing here")

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            assert discover_local_servers(client=client) == []

    def test_only_loopback_addresses_are_probed(self) -> None:
        """Discovery must not touch anything beyond this machine.

        It runs when settings open, unprompted, so scanning a network would be
        both surprising and rude.
        """
        from voxforge_core.cleanup.client import KNOWN_LOCAL_SERVERS
        from voxforge_core.cleanup.endpoint import EndpointTier, classify_endpoint

        for _name, url in KNOWN_LOCAL_SERVERS:
            assert classify_endpoint(url) is EndpointTier.LOCAL
