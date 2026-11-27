"""The worker loop: newline-delimited JSON on stdin and stdout.

Every reply is exactly one line on stdout; anything diagnostic goes to stderr,
which the supervisor captures. The same shape as the Piper and Whisper
workers, with ``translate`` in place of their audio methods.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, TextIO

from voxforge_engine_opusmt.engine import OpusMtEngine
from voxforge_engine_opusmt.prepare import PrepareError

__all__ = ["main", "serve"]


def _write(stdout: TextIO, payload: dict[str, Any]) -> None:
    # ASCII on the wire, escapes included. Translations are rarely ASCII, and
    # escaping them means no pipe, socket, or locale between here and the
    # supervisor ever has to agree on an encoding.
    stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    stdout.flush()


def _handle(
    engine: OpusMtEngine, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    if method == "ping":
        return {"pong": True, "loaded": engine.loaded}

    if method == "load":
        model = engine.load(
            Path(str(params["model_dir"])), threads=int(params.get("threads", 0))
        )
        return {"model": model}

    if method == "unload":
        engine.unload()
        return {}

    if method == "translate":
        texts = params["texts"]
        if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
            raise TypeError("texts must be a list of strings")
        return {
            "texts": engine.translate(texts, beam_size=int(params.get("beam_size", 4)))
        }

    raise ValueError(f"unknown method: {method}")


def serve(engine: OpusMtEngine, stdin: TextIO, stdout: TextIO) -> int:
    """Answer requests from ``stdin`` until it closes or a shutdown arrives."""
    for line in stdin:
        line = line.strip()
        if not line:
            continue

        try:
            request = json.loads(line)
            request_id = int(request.get("id", -1))
            method = str(request.get("method", ""))
            params = request.get("params") or {}
        except (json.JSONDecodeError, TypeError, ValueError, AttributeError) as error:
            _write(stdout, _failure(-1, "malformed_request", str(error)))
            continue

        if method == "shutdown":
            _write(stdout, {"id": request_id, "ok": True, "result": {}})
            return 0

        try:
            result = _handle(engine, method, params)
        except FileNotFoundError as error:
            _write(stdout, _failure(request_id, "model_not_found", str(error)))
        except PrepareError as error:
            _write(stdout, _failure(request_id, "model_unusable", str(error)))
        except (KeyError, TypeError, ValueError) as error:
            _write(stdout, _failure(request_id, "bad_request", str(error)))
        except Exception as error:
            # Deliberately broad, as in the other workers: report and stay up,
            # so the loaded model survives for the next caller (ADR-011).
            traceback.print_exc(file=sys.stderr)
            _write(
                stdout,
                _failure(
                    request_id, "engine_error", f"{type(error).__name__}: {error}"
                ),
            )
        else:
            _write(stdout, {"id": request_id, "ok": True, "result": result})

    return 0


def _failure(request_id: int, code: str, message: str) -> dict[str, Any]:
    return {"id": request_id, "ok": False, "error": {"code": code, "message": message}}


def main() -> int:
    """Serve on the process's own stdin and stdout."""
    return serve(OpusMtEngine(), sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
