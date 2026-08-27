"""Classifying where a cleanup endpoint actually is.

ADR-014. This is a **security control, not a label**: it decides how strong an
acknowledgement the user is shown before transcript text is sent somewhere, and
getting it wrong in the permissive direction means sending private text to a
public host under a reassuring "on this machine" badge.

It therefore fails closed. Anything that cannot be confidently classified as
local or private is treated as public, because the expensive mistake is calling
a public host local and never the reverse.

What it deliberately does **not** do is resolve DNS. That would make the
verdict depend on a network round-trip whose answer can change between the
check and the request -- a time-of-check to time-of-use gap that an attacker
controlling the record can drive -- and it would leak the configured hostname
to a resolver before the user has agreed to anything.
"""

from __future__ import annotations

import ipaddress
from enum import StrEnum
from urllib.parse import urlsplit

__all__ = ["EndpointTier", "classify_endpoint", "describe_tier"]


class EndpointTier(StrEnum):
    """Where an endpoint sits relative to the user."""

    #: Loopback. Nothing leaves the machine.
    LOCAL = "local"
    #: A private or link-local address, or a .local name. Stays on the LAN,
    #: unencrypted if the scheme is plain HTTP.
    PRIVATE = "private"
    #: Anything else, and anything unclassifiable.
    PUBLIC = "public"


#: Suffixes that mDNS and typical LAN setups reserve for local names.
_PRIVATE_SUFFIXES = (".local", ".internal", ".lan", ".home.arpa")

_LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain"})


def classify_endpoint(url: str) -> EndpointTier:
    """Classify a base URL by the address it dials.

    Returns ``PUBLIC`` for anything malformed or ambiguous.
    """
    host = _extract_host(url)
    if host is None:
        return EndpointTier.PUBLIC

    address = _parse_address(host)
    if address is not None:
        return _classify_address(address)

    return _classify_name(host)


def _extract_host(url: str) -> str | None:
    """The hostname, or None if the URL is not usable.

    Rejects a URL carrying userinfo outright. `http://127.0.0.1@evil.example/`
    is a request to evil.example that reads like one to loopback, and it is a
    deliberate spoof rather than a configuration anyone makes by accident --
    so it is refused rather than merely classified public.
    """
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None

    if parts.scheme not in {"http", "https"}:
        return None
    if "@" in parts.netloc:
        return None

    try:
        host = parts.hostname
    except ValueError:
        # urlsplit raises on malformed IPv6 brackets rather than returning.
        return None

    return host.strip().rstrip(".").casefold() if host else None


def _parse_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse a literal IP address, in any form Python accepts.

    ``ip_address`` handles decimal-encoded IPv4 such as ``2130706433`` only via
    the integer constructor, not from a string, so those arrive here as a
    hostname. They are covered by _classify_name, which refuses anything
    all-numeric rather than guessing.
    """
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _classify_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> EndpointTier:
    # IPv4-mapped and 6to4-style IPv6 addresses wrap a v4 address that carries
    # the real meaning. Unwrap before deciding, or ::ffff:127.0.0.1 reads as an
    # ordinary global v6 address.
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped or getattr(address, "sixtofour", None)
        if mapped is not None:
            address = mapped

    if address.is_loopback:
        return EndpointTier.LOCAL
    if address.is_private or address.is_link_local:
        return EndpointTier.PRIVATE
    return EndpointTier.PUBLIC


def _classify_name(host: str) -> EndpointTier:
    if host in _LOCAL_NAMES:
        return EndpointTier.LOCAL

    # An all-numeric host that is not a valid address is an encoding trick --
    # decimal or octal notation that some resolvers accept. Refused rather
    # than decoded, because decoding it correctly for every resolver is not
    # something worth being confident about.
    if host.replace(".", "").isdigit():
        return EndpointTier.PUBLIC

    if any(host.endswith(suffix) for suffix in _PRIVATE_SUFFIXES):
        return EndpointTier.PRIVATE

    # A name that merely *contains* a loopback address is public:
    # 127.0.0.1.evil.example resolves to whatever evil.example says.
    return EndpointTier.PUBLIC


def describe_tier(tier: EndpointTier, host: str) -> str:
    """A sentence the user reads before agreeing to send anything."""
    if tier is EndpointTier.LOCAL:
        return (
            f"{host} is on this machine. Transcript text will not leave your computer."
        )
    if tier is EndpointTier.PRIVATE:
        return (
            f"{host} is on your local network. Transcript text will leave this "
            "computer and reach that server. Over plain HTTP it is readable by "
            "anything else on the network."
        )
    return (
        f"{host} is outside your network. Transcript text will be sent over the "
        "internet to that host. VoxForge cannot see what happens to it there."
    )
