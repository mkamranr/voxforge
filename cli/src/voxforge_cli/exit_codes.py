"""Exit codes that mean something.

Spec section 3 asks for "exit codes that mean something", which is a request
for a script to be able to branch on the failure without parsing English. Each
value below names a condition a caller might reasonably handle differently:
retry, install something, ask the user, or give up.

Following convention, 0 is success and 2 is a usage error, because that is what
argparse already emits and what shells expect.
"""

from __future__ import annotations

from enum import IntEnum

__all__ = ["ExitCode"]


class ExitCode(IntEnum):
    """Process exit statuses."""

    OK = 0
    #: An error with no more specific code. Something to report, not to handle.
    FAILURE = 1
    #: Bad arguments. argparse's own value; not raised by hand.
    USAGE = 2
    #: No engine can do this. Install one, or run bootstrap.
    NO_ENGINE = 3
    #: The engine exists but its model is not downloaded.
    MODEL_MISSING = 4
    #: The named voice profile, take, or model does not exist.
    NOT_FOUND = 5
    #: Refused on policy grounds -- spec section 6, watermarking and consent.
    POLICY = 6
    #: The engine crashed, hung, or otherwise failed mid-job. Retryable.
    ENGINE_FAILURE = 7
