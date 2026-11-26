"""Make the engine importable without installing it.

The engine has its own environment (ADR-011), which the root test suite does
not have. Nothing tested here imports CTranslate2 or SentencePiece -- those
are behind seams -- so the source on the path is enough.
"""

from __future__ import annotations

import sys
from pathlib import Path

ENGINE_SRC = Path(__file__).resolve().parents[1] / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))
