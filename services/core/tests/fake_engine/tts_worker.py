"""A stub TTS engine that writes real WAV files without any model.

Used by the synthesis-service tests. The alternative -- driving Piper -- would
make every test depend on a 60 MB download and pay two seconds of model load to
exercise orchestration logic that has nothing to do with audio quality.

It produces a tone whose length scales with the text, so duration assertions
mean something.
"""

from __future__ import annotations

import json
import math
import random
import struct
import sys
import wave

RATE = 22050


def synthesize(text: str, output_path: str) -> dict[str, object]:
    seconds = max(0.6, len(text) * 0.06)
    count = int(seconds * RATE)

    # Broadband, not a tone. The watermark lives between 1.5 and 6 kHz, and an
    # earlier version of this stub used three harmonics -- only one of which
    # landed in that band -- so watermarked stub audio failed detection while
    # real speech detected comfortably. The fixture was the problem, not the
    # watermark, and a fixture that cannot carry a mark cannot test one.
    harmonics = [(110 * n, 1.0 / n) for n in range(1, 40)]
    # Seeded and non-cryptographic on purpose: this is test audio, and it
    # must be identical on every run so assertions are stable.
    noise = random.Random(4242)  # noqa: S311

    frames = bytearray()
    for index in range(count):
        value = 0.0
        for frequency, weight in harmonics:
            if frequency < RATE / 2:
                value += weight * math.sin(2 * math.pi * frequency * index / RATE)
        value = value / 4.0 + noise.uniform(-0.08, 0.08)
        # Syllable-rate envelope, so the signal has quiet and loud passages the
        # way speech does.
        value *= 0.45 + 0.45 * math.sin(2 * math.pi * 3 * index / RATE)
        frames += struct.pack("<h", int(max(-1.0, min(1.0, value)) * 26000))

    with wave.open(output_path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(bytes(frames))

    return {"sample_rate": RATE, "duration_seconds": count / RATE, "frames": count}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request = json.loads(line)
        request_id = request.get("id", -1)
        method = request.get("method", "")
        params = request.get("params") or {}

        if method == "shutdown":
            print(json.dumps({"id": request_id, "ok": True, "result": {}}), flush=True)
            return 0

        try:
            if method == "ping":
                result: dict[str, object] = {"pong": True}
            elif method == "load":
                result = {"sample_rate": RATE}
            elif method == "unload":
                result = {}
            elif method == "synthesize":
                result = synthesize(str(params["text"]), str(params["output_path"]))
            else:
                raise ValueError(f"unknown method: {method}")
            print(
                json.dumps({"id": request_id, "ok": True, "result": result}), flush=True
            )
        except Exception as error:
            print(
                json.dumps(
                    {
                        "id": request_id,
                        "ok": False,
                        "error": {"code": "engine_error", "message": str(error)},
                    }
                ),
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
