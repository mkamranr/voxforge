"""Consent classification for voice profiles.

Spec section 6.1: creating a profile requires selecting how the voice was
obtained, that choice is stored with the profile, shown on every card, and
surfaced in exports.

This lives in the domain layer rather than in the database module because the
API schemas, the CLI, and the provenance manifest all need it, and none of them
should have to import the ORM to ask what a consent class is.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = ["ConsentClass", "requires_reference"]


class ConsentClass(StrEnum):
    """How the right to use this voice was established.

    Deliberately closed. A free-text field would let "consent" mean anything and
    would make the export column unreadable; four values force the question to
    be answered rather than described.
    """

    #: The user's own voice.
    OWN_VOICE = "own_voice"

    #: Documented permission from the speaker. Requires a reference.
    DOCUMENTED_CONSENT = "documented_consent"

    #: Designed or synthetic, not modelled on a specific real person.
    SYNTHETIC = "synthetic"

    #: Public-domain or licensed asset. Requires a reference.
    LICENSED = "licensed"


def requires_reference(consent_class: ConsentClass) -> bool:
    """Whether this class must carry a free-text reference.

    "I have documented consent" and "this is licensed" are claims about an
    external artifact -- a signed release, a licence grant. A claim of that kind
    with nowhere pointing at the artifact is not a record, it is an assertion.

    "My own voice" and "synthetic" are claims about the user's own situation and
    need no external reference.
    """
    return consent_class in {
        ConsentClass.DOCUMENTED_CONSENT,
        ConsentClass.LICENSED,
    }
