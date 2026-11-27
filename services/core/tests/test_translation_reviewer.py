"""The reflect and adapt passes over an OpenAI-compatible endpoint (ADR-019)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx2 as httpx
import pytest

from voxforge_core.cleanup.client import (
    CleanupEndpointConfig,
    EndpointError,
    complete_chat,
)
from voxforge_core.cleanup.settings import CleanupSettings, save_settings
from voxforge_core.translation.chain import translate_segment
from voxforge_core.translation.reviewer import EndpointReviewer, reviewer_from_settings

KEY = "sk-secret-key-1"
CONFIG = CleanupEndpointConfig(
    base_url="http://127.0.0.1:11434/v1", model="llama3", api_key=KEY
)

Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def _reply(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


class Recorder:
    """Answers each request in turn and keeps what was sent."""

    def __init__(self, *answers: str) -> None:
        """Queue ``answers`` for successive requests."""
        self.answers = list(answers)
        self.bodies: list[dict[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        return _reply(self.answers.pop(0))


class TestCompleteChat:
    def test_returns_the_assistant_text(self) -> None:
        with _client(lambda _r: _reply("  Hallo.  ")) as client:
            assert complete_chat([], CONFIG, client=client) == "Hallo."

    def test_is_deterministic(self) -> None:
        recorder = Recorder("x")
        with _client(recorder) as client:
            complete_chat([{"role": "user", "content": "hi"}], CONFIG, client=client)
        assert recorder.bodies[0]["temperature"] == 0.0

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(500),
            httpx.Response(200, json={"choices": []}),
            httpx.Response(200, json={"choices": [{"message": {"content": "  "}}]}),
            httpx.Response(200, content=b"not json"),
        ],
    )
    def test_every_failure_raises_one_type(self, response: httpx.Response) -> None:
        with _client(lambda _r: response) as client, pytest.raises(EndpointError):
            complete_chat([], CONFIG, client=client)

    def test_the_key_never_reaches_the_error(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"refused, token {KEY}")

        with _client(handler) as client, pytest.raises(EndpointError) as caught:
            complete_chat([], CONFIG, client=client)
        assert KEY not in str(caught.value)


class TestReviewer:
    def test_critique_sends_both_lines_and_the_target(self) -> None:
        recorder = Recorder("Too formal.")
        with _client(recorder) as client:
            critique = EndpointReviewer(CONFIG, client=client).critique(
                "See you!", "Auf Wiedersehen!", "de"
            )

        assert critique == "Too formal."
        messages = recorder.bodies[0]["messages"]
        assert isinstance(messages, list)
        assert "into de" in messages[0]["content"]
        assert "See you!" in messages[1]["content"]
        assert "Auf Wiedersehen!" in messages[1]["content"]

    def test_adapt_asks_for_the_budget_and_strips_quotes(self) -> None:
        recorder = Recorder("„Bis dann!“")
        with _client(recorder) as client:
            adapted = EndpointReviewer(CONFIG, client=client).adapt(
                "See you!", "Auf Wiedersehen!", "Too formal.", "de", 84
            )

        assert adapted == "Bis dann!"
        messages = recorder.bodies[0]["messages"]
        assert isinstance(messages, list)
        assert "at most 84 characters" in messages[0]["content"]
        assert "Too formal." in messages[1]["content"]

    def test_the_repr_hides_the_key(self) -> None:
        assert KEY not in repr(EndpointReviewer(CONFIG))

    def test_a_failing_endpoint_leaves_the_literal_through_the_chain(self) -> None:
        """The chain's contract, exercised with the real reviewer."""

        class Literal:
            def translate(self, text: str, source: str | None, target: str) -> str:
                return "Auf Wiedersehen!"

        with _client(lambda _r: httpx.Response(503)) as client:
            result = translate_segment(
                "See you!",
                "en",
                "de",
                Literal(),
                EndpointReviewer(CONFIG, client=client),
            )

        assert result.final == "Auf Wiedersehen!"
        assert not result.used_chain
        assert result.chain_error == "HTTP 503"

    def test_the_whole_chain_with_the_real_reviewer(self) -> None:
        class Literal:
            def translate(self, text: str, source: str | None, target: str) -> str:
                return "Auf Wiedersehen!"

        with _client(Recorder("Too formal.", "Bis dann!")) as client:
            result = translate_segment(
                "See you!",
                "en",
                "de",
                Literal(),
                EndpointReviewer(CONFIG, client=client),
            )

        assert result.used_chain
        assert (result.literal, result.critique, result.final) == (
            "Auf Wiedersehen!",
            "Too formal.",
            "Bis dann!",
        )


class TestFromSettings:
    URL = "http://127.0.0.1:11434/v1"

    def _save(self, data_dir: Path, **fields: object) -> None:
        save_settings(data_dir, CleanupSettings(**fields))  # type: ignore[arg-type]

    def test_nothing_configured_means_no_reviewer(self, tmp_path: Path) -> None:
        assert reviewer_from_settings(tmp_path) is None

    def test_a_disabled_endpoint_is_not_used(self, tmp_path: Path) -> None:
        self._save(
            tmp_path,
            enabled=False,
            base_url=self.URL,
            model="m",
            acknowledged_url=self.URL,
        )
        assert reviewer_from_settings(tmp_path) is None

    def test_an_unacknowledged_endpoint_is_not_used(self, tmp_path: Path) -> None:
        """ADR-014 rule 2: enabling requires acknowledging where text goes."""
        self._save(tmp_path, enabled=True, base_url=self.URL, model="m")
        assert reviewer_from_settings(tmp_path) is None

    def test_an_endpoint_changed_since_acknowledgement_is_not_used(
        self, tmp_path: Path
    ) -> None:
        self._save(
            tmp_path,
            enabled=True,
            base_url="https://api.example.com/v1",
            model="m",
            acknowledged_url=self.URL,
        )
        assert reviewer_from_settings(tmp_path) is None

    def test_an_enabled_acknowledged_endpoint_is_used(self, tmp_path: Path) -> None:
        self._save(
            tmp_path,
            enabled=True,
            base_url=self.URL,
            model="m",
            acknowledged_url=self.URL,
        )
        reviewer = reviewer_from_settings(tmp_path)
        assert reviewer is not None
        assert reviewer.config.base_url == self.URL
        assert reviewer.config.model == "m"
