"""The worker loop: newline-delimited JSON on stdin and stdout.

Every reply is exactly one line on stdout. Anything diagnostic goes to stderr,
which the supervisor captures -- a stray print to stdout would be parsed as a
malformed response and fail the call it landed in the middle of.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

from voxforge_engine_piper.engine import PiperEngine


def _reply(request_id: int, result: dict[str, Any]) -> None:
    sys.stdout.write(
        json.dumps(
            {"id": request_id, "ok": True, "result": result}, separators=(",", ":")
        )
        + "\n"
    )
    sys.stdout.flush()


def _fail(request_id: int, code: str, message: str) -> None:
    sys.stdout.write(
        json.dumps(
            {
                "id": request_id,
                "ok": False,
                "error": {"code": code, "message": message},
            },
            separators=(",", ":"),
        )
        + "\n"
    )
    sys.stdout.flush()


def _handle(engine: PiperEngine, method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "ping":
        return {"pong": True, "loaded": engine.loaded}

    if method == "load":
        rate = engine.load(Path(str(params["model_path"])))
        return {"sample_rate": rate}

    if method == "unload":
        engine.unload()
        return {}

    if method == "synthesize":
        result = engine.synthesize(
            str(params["text"]),
            Path(str(params["output_path"])),
            length_scale=_optional_float(params.get("length_scale")),
            noise_scale=_optional_float(params.get("noise_scale")),
            noise_w=_optional_float(params.get("noise_w")),
        )
        return {
            "sample_rate": result.sample_rate,
            "duration_seconds": result.duration_seconds,
            "frames": result.frames,
        }

    raise ValueError(f"unknown method: {method}")


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def main() -> int:
    """Read requests until stdin closes or a shutdown arrives."""
    engine = PiperEngine()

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
            # Deliberately broad. An engine that dies on an unexpected error
            # takes its loaded model with it and costs the next caller a
            # two-second reload; reporting it and staying up is the behaviour
            # ADR-011 asks for. The traceback goes to stderr, which the
            # supervisor captures and attaches.
            traceback.print_exc(file=sys.stderr)
            _fail(request_id, "engine_error", f"{type(error).__name__}: {error}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
