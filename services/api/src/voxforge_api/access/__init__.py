"""Access to the backend when it is exposed beyond loopback (ADR-029)."""

from voxforge_api.access.classes import AccessClass, access, access_of
from voxforge_api.access.gate import CREDENTIAL_SCOPE_KEY, accept, gate
from voxforge_api.access.sharing import Sharing

__all__ = [
    "CREDENTIAL_SCOPE_KEY",
    "AccessClass",
    "Sharing",
    "accept",
    "access",
    "access_of",
    "gate",
]
