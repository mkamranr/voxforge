"""The worker loop: newline-delimited JSON on stdin and stdout.

The same protocol as every other engine. Every reply is exactly one line on
stdout; anything diagnostic goes to stderr, which the supervisor captures.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

from voxforge_engine_diarize.engine import DiarizeEngine


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _reply(request_id: int, result: dict[str, Any]) -> None:
    _write({"id": request_id, "ok": True, "result": result})


def _fail(request_id: int, code: str, message: str) -> None:
    _write({"id": request_id, "ok": False, "error": {"code": code, "message": message}})


def _speakers(value: Any) -> int | None:
    """The requested count, or ``None`` for automatic. Zero means automatic."""
    if value is None:
        return None
    count = int(value)
    if count < 0:
        raise ValueError(f"speakers must be positive, got {count}")
    return count or None


def _handle(
    engine: DiarizeEngine, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    if method == "ping":
        return {"pong": True, "loaded": engine.loaded}

    if method == "load":
        engine.load(
            Path(str(params["segmentation"])),
            Path(str(params["embedding"])),
            threads=int(params.get("threads", 4)),
            window_shift=float(params.get("window_shift", 0.1)),
        )
        return {}

    if method == "unload":
        engine.unload()
        return {}

    if method == "diarize":
        result = engine.diarize(
            Path(str(params["audio_path"])),
            speakers=_speakers(params.get("speakers")),
            threshold=float(params.get("threshold", 0.5)),
        )
        return {
            "duration_seconds": result.duration_seconds,
            "speakers": result.speakers,
            "turns": [
                {"start": turn.start, "end": turn.end, "speaker": turn.speaker}
                for turn in result.turns
            ],
        }

    raise ValueError(f"unknown method: {method}")


def main() -> int:
    """Read requests until stdin closes or a shutdown arrives."""
    engine = DiarizeEngine()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            request = json.loads(line)
            request_id = int(request.get("id", -1))
            method = str(request.get("method", ""))
            params = request.get("params") or {}
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            _fail(-1, "malformed_request", str(error))
            continue

        if method == "shutdown":
            _reply(request_id, {})
            return 0

        try:
            _reply(request_id, _handle(engine, method, params))
        except FileNotFoundError as error:
            _fail(request_id, "model_not_found", str(error))
        except (KeyError, TypeError, ValueError) as error:
            _fail(request_id, "bad_request", str(error))
        except Exception as error:
            # Broad on purpose, as in the other engines: reporting and staying
            # up keeps the loaded models for the next caller (ADR-011).
            traceback.print_exc(file=sys.stderr)
            _fail(request_id, "engine_error", f"{type(error).__name__}: {error}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
