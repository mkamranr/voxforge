"""The worker loop: newline-delimited JSON on stdin and stdout.

The same shape as the other engine workers, with ``separate`` as the work
method. Audio never crosses this channel: the caller names the input and both
output paths on the shared volume, and this process reads and writes them.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any, TextIO

from voxforge_engine_demucs.engine import DemucsEngine

__all__ = ["main", "serve"]


def _write(stdout: TextIO, payload: dict[str, Any]) -> None:
    stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    stdout.flush()


def _failure(request_id: int, code: str, message: str) -> dict[str, Any]:
    return {"id": request_id, "ok": False, "error": {"code": code, "message": message}}


def _handle(
    engine: DemucsEngine, method: str, params: dict[str, Any]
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

    if method == "separate":
        return engine.separate(
            Path(str(params["audio_path"])),
            Path(str(params["vocals_path"])),
            Path(str(params["bed_path"])),
            shifts=int(params.get("shifts", 1)),
        )

    raise ValueError(f"unknown method: {method}")


def serve(engine: DemucsEngine, stdin: TextIO, stdout: TextIO) -> int:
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
            _write(stdout, _failure(request_id, "not_found", str(error)))
        except (KeyError, TypeError, ValueError) as error:
            _write(stdout, _failure(request_id, "bad_request", str(error)))
        except Exception as error:
            # Report and stay up, as in the other workers (ADR-011).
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


def main() -> int:
    """Serve on the process's own stdin and stdout."""
    return serve(DemucsEngine(), sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
