"""A stand-in engine for supervisor tests.

Deliberately not Piper: the supervisor's job is process lifecycle, and a real
engine would make every test pay a two-second model load and a 60 MB download
to exercise behaviour that has nothing to do with audio. This one can be told
to misbehave in the specific ways the supervisor has to survive.
"""

from __future__ import annotations

import json
import sys
import time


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

        if method == "ping":
            behaviour = params.get("behaviour")

            if behaviour == "crash":
                sys.stderr.write("fake engine: deliberate crash\n")
                sys.stderr.flush()
                return 3

            if behaviour == "hang":
                time.sleep(3600)

            if behaviour == "garbage":
                print("this is not json", flush=True)
                continue

            if behaviour == "wrong_id":
                print(
                    json.dumps({"id": request_id + 999, "ok": True, "result": {}}),
                    flush=True,
                )
                continue

            print(
                json.dumps({"id": request_id, "ok": True, "result": {"pong": True}}),
                flush=True,
            )
            continue

        print(
            json.dumps(
                {
                    "id": request_id,
                    "ok": False,
                    "error": {"code": "bad_request", "message": f"unknown: {method}"},
                }
            ),
            flush=True,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
