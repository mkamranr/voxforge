"""Endpoint classification and the credential-handling around it.

ADR-014 calls the classifier a security control rather than a label, so it is
tested like one: the spoofing cases matter more than the happy path, and the
question asked throughout is "can this be tricked into saying local?" -- because
that is the mistake that sends private text somewhere under a reassuring badge.
"""

from __future__ import annotations

import pytest

from voxforge_core.cleanup.client import CleanupEndpointConfig, redact
from voxforge_core.cleanup.endpoint import (
    EndpointTier,
    classify_endpoint,
    describe_tier,
)


class TestLocalEndpoints:
    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost:11434/v1",
            "http://localhost/v1",
            "http://127.0.0.1:8000/v1",
            "http://127.0.0.1/v1",
            # The whole 127/8 range is loopback, not just .0.1.
            "http://127.1.2.3:8080/v1",
            "http://[::1]:8000/v1",
            "https://localhost:8443/v1",
            # IPv4-mapped IPv6 wrapping a loopback address.
            "http://[::ffff:127.0.0.1]/v1",
            # Trailing dot is a fully-qualified name, still localhost.
            "http://localhost./v1",
            "http://LOCALHOST:11434/v1",
        ],
    )
    def test_recognised_as_local(self, url: str) -> None:
        assert classify_endpoint(url) is EndpointTier.LOCAL


class TestPrivateEndpoints:
    @pytest.mark.parametrize(
        "url",
        [
            "http://192.168.1.50:8000/v1",
            "http://10.0.0.5/v1",
            "http://172.16.4.2:11434/v1",
            "http://169.254.10.10/v1",
            "http://ollama.local/v1",
            "http://gpubox.lan:8000/v1",
            "http://server.internal/v1",
            "http://[fd00::1]:8000/v1",
        ],
    )
    def test_recognised_as_private(self, url: str) -> None:
        assert classify_endpoint(url) is EndpointTier.PRIVATE


class TestSpoofing:
    """The cases the classifier exists to survive.

    Each of these reads as local or private to a human skimming it, and each
    actually dials somewhere else.
    """

    @pytest.mark.parametrize(
        ("url", "why"),
        [
            (
                "http://127.0.0.1.evil.example/v1",
                "a public name that merely begins with a loopback address",
            ),
            (
                "http://127.0.0.1@evil.example/v1",
                "userinfo: the request goes to evil.example",
            ),
            (
                "http://localhost@evil.example/v1",
                "the same trick with a name",
            ),
            (
                "http://192.168.1.1.evil.example/v1",
                "a public name beginning with a private address",
            ),
            (
                "http://2130706433/v1",
                "decimal encoding of 127.0.0.1, which some resolvers accept",
            ),
            (
                "http://0177.0.0.1/v1",
                "octal encoding of a loopback address",
            ),
            (
                "http://evil.example/localhost/v1",
                "loopback in the path, not the host",
            ),
            (
                "http://notlocalhost/v1",
                "a name that merely contains 'localhost'",
            ),
            (
                "http://local.evil.example/v1",
                "'.local' as a label rather than a suffix",
            ),
        ],
    )
    def test_treated_as_public(self, url: str, why: str) -> None:
        assert classify_endpoint(url) is EndpointTier.PUBLIC, why


class TestFailClosed:
    """Anything unclassifiable is public.

    The expensive mistake is calling a public host local, so ambiguity resolves
    towards the stronger warning rather than the reassuring one.
    """

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            "not a url",
            "ftp://127.0.0.1/",
            "file:///etc/passwd",
            "//127.0.0.1/v1",
            "http://",
            "http://[::1",
            "javascript:alert(1)",
            "HTTP://127.0.0.1\\@evil.example/",
        ],
    )
    def test_unparseable_or_unsupported_is_public(self, url: str) -> None:
        assert classify_endpoint(url) is EndpointTier.PUBLIC

    def test_a_public_address_is_public(self) -> None:
        assert classify_endpoint("https://api.openai.com/v1") is EndpointTier.PUBLIC


class TestDescriptions:
    def test_local_says_nothing_leaves(self) -> None:
        message = describe_tier(EndpointTier.LOCAL, "localhost")
        assert "not leave your computer" in message

    def test_private_warns_about_plain_http(self) -> None:
        # A LAN endpoint over HTTP is readable by anything on that LAN, and the
        # user should know before agreeing.
        message = describe_tier(EndpointTier.PRIVATE, "gpubox.lan")
        assert "local network" in message
        assert "readable" in message

    def test_public_is_unambiguous(self) -> None:
        message = describe_tier(EndpointTier.PUBLIC, "api.example.com")
        assert "outside your network" in message
        assert "internet" in message

    def test_every_description_names_the_host(self) -> None:
        # A warning that does not say where is a warning nobody can act on.
        for tier in EndpointTier:
            assert "example.host" in describe_tier(tier, "example.host")


class TestCredentialHandling:
    # A fake key. The whole point of these tests is that it must not turn up
    # anywhere it should not.
    SECRET = "sk-supersecretkey-abcdef123456"  # noqa: S105

    def test_the_config_repr_never_shows_the_key(self) -> None:
        """The default dataclass repr would put it in every log line.

        And in every exception carrying a config, and in every debugger
        session someone screenshots. A key seen once must be rotated.
        """
        config = CleanupEndpointConfig(
            base_url="http://127.0.0.1:8000/v1", model="m", api_key=self.SECRET
        )
        assert self.SECRET not in repr(config)
        assert "api_key=<set>" in repr(config)

    def test_the_repr_distinguishes_set_from_unset(self) -> None:
        config = CleanupEndpointConfig(base_url="http://127.0.0.1/v1", model="m")
        assert "api_key=<unset>" in repr(config)

    def test_the_repr_still_shows_useful_things(self) -> None:
        config = CleanupEndpointConfig(
            base_url="http://127.0.0.1:8000/v1", model="llama3", api_key=self.SECRET
        )
        assert "llama3" in repr(config)
        assert "local" in repr(config)

    def test_redact_removes_the_key(self) -> None:
        assert self.SECRET not in redact(f"failed with {self.SECRET}", self.SECRET)

    def test_redact_leaves_other_text_alone(self) -> None:
        assert redact("connection refused", self.SECRET) == "connection refused"

    def test_redact_handles_no_key(self) -> None:
        assert redact("connection refused", None) == "connection refused"

    def test_redact_ignores_implausibly_short_secrets(self) -> None:
        # Redacting a three-character "key" would blank out ordinary words and
        # make errors unreadable for no security benefit.
        assert redact("the cat sat", "at") == "the cat sat"

    def test_the_config_reports_its_tier(self) -> None:
        assert (
            CleanupEndpointConfig(base_url="http://127.0.0.1:11434/v1", model="m").tier
            is EndpointTier.LOCAL
        )
        assert (
            CleanupEndpointConfig(base_url="https://api.example.com/v1", model="m").tier
            is EndpointTier.PUBLIC
        )
