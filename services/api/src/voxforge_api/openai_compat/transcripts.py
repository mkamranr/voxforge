"""A finished transcription in OpenAI's ``response_format`` shapes (ADR-027)."""

from __future__ import annotations

from typing import Final

from fastapi.responses import JSONResponse, PlainTextResponse, Response

from voxforge_core.asr.subtitles import to_srt, to_vtt
from voxforge_core.asr.transcription import TranscriptionResult

__all__ = ["GRANULARITIES", "TRANSCRIPT_FORMATS", "render"]

TRANSCRIPT_FORMATS: Final = ("json", "text", "srt", "vtt", "verbose_json")
GRANULARITIES: Final = frozenset({"segment", "word"})


def _number(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _segment(position: int, segment: dict[str, object]) -> dict[str, object]:
    return {
        "id": position,
        "seek": 0,
        "start": _number(segment.get("start")),
        "end": _number(segment.get("end")),
        "text": str(segment.get("text", "")),
        "tokens": [],
        "temperature": 0.0,
        "avg_logprob": _number(segment.get("avg_logprob")),
        "compression_ratio": 0.0,
        "no_speech_prob": _number(segment.get("no_speech_prob")),
    }


def _words(segments: list[dict[str, object]]) -> list[dict[str, object]]:
    words: list[dict[str, object]] = []
    for segment in segments:
        listed = segment.get("words")
        if not isinstance(listed, list):
            continue
        for word in listed:
            if isinstance(word, dict):
                words.append(
                    {
                        "word": str(word.get("text", "")).strip(),
                        "start": _number(word.get("start")),
                        "end": _number(word.get("end")),
                    }
                )
    return words


def render(
    result: TranscriptionResult, response_format: str, granularities: set[str]
) -> Response:
    """``result`` as ``response_format`` asks."""
    text = result.text.strip()
    if response_format == "text":
        return PlainTextResponse(text + "\n" if text else "")
    if response_format == "srt":
        return PlainTextResponse(to_srt(result.segments))
    if response_format == "vtt":
        return PlainTextResponse(to_vtt(result.segments), media_type="text/vtt")
    if response_format == "json":
        return JSONResponse({"text": text})

    body: dict[str, object] = {
        "task": "transcribe",
        "language": result.language,
        "duration": result.duration_seconds,
        "text": text,
    }
    if "segment" in granularities or not granularities:
        body["segments"] = [
            _segment(position, segment)
            for position, segment in enumerate(result.segments)
        ]
    if "word" in granularities:
        body["words"] = _words(result.segments)
    return JSONResponse(body)
