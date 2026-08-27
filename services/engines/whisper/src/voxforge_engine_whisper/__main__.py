"""The worker loop: newline-delimited JSON on stdin and stdout.

Every reply is exactly one line on stdout; anything diagnostic goes to stderr,
which the supervisor captures. A stray print to stdout would be parsed as a
malformed response and fail whichever call it landed in the middle of.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

from voxforge_engine_whisper.engine import WhisperEngine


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


def _handle(
    engine: WhisperEngine, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    if method == "ping":
        return {"pong": True, "loaded": engine.loaded}

    if method == "load":
        model = engine.load(
            Path(str(params["model_dir"])),
            compute_type=str(params.get("compute_type") or "int8"),
        )
        return {"model": model}

    if method == "unload":
        engine.unload()
        return {}

    if method == "transcribe":
        result = engine.transcribe(
            Path(str(params["audio_path"])),
            language=params.get("language") or None,
            word_timestamps=bool(params.get("word_timestamps", True)),
            beam_size=int(params.get("beam_size", 1)),
            vad=bool(params.get("vad", True)),
        )
        return {
            "language": result.language,
            "language_probability": result.language_probability,
            "duration_seconds": result.duration_seconds,
            "text": result.text,
            "segments": [
                {
                    "index": segment.index,
                    "text": segment.text,
                    "start": segment.start,
                    "end": segment.end,
                    "avg_logprob": segment.avg_logprob,
                    "no_speech_prob": segment.no_speech_prob,
                    "words": [
                        {
                            "text": word.text,
                            "start": word.start,
                            "end": word.end,
                            "probability": word.probability,
                        }
                        for word in segment.words
                    ],
                }
                for segment in result.segments
            ],
        }

    raise ValueError(f"unknown method: {method}")


def main() -> int:
    """Read requests until stdin closes or a shutdown arrives."""
    engine = WhisperEngine()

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
            # Deliberately broad, matching the Piper worker. An engine that
            # dies on an unexpected error takes its loaded model with it and
            # costs the next caller a reload; reporting and staying up is what
            # ADR-011 asks for. The traceback goes to stderr, which the
            # supervisor captures and attaches to the error it reports.
            traceback.print_exc(file=sys.stderr)
            _fail(request_id, "engine_error", f"{type(error).__name__}: {error}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
