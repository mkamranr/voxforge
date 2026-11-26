"""Make the gateway importable without installing it.

The gateway is not a workspace member: it is stdlib-only and is copied into
engine images rather than installed into the backend's environment (ADR-018).
Its tests run under the root test suite, so its source is put on the path here.
"""

from __future__ import annotations

import sys
from pathlib import Path

GATEWAY_SRC = Path(__file__).resolve().parents[1] / "src"
if str(GATEWAY_SRC) not in sys.path:
    sys.path.insert(0, str(GATEWAY_SRC))
