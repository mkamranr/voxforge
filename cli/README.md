# `voxforge`

The command-line interface. Scriptable, with JSON output and exit codes that
mean something (spec §3).

Since M5 it is deployed inside the api container, next to the data it reads
(ADR-018). From a checkout, `scripts/voxforge <command>` runs it there. File
arguments must be in `./media`, which the wrapper rewrites to `/media/...`.
The examples below are written as the CLI sees them.

## Commands

```sh
voxforge models list
voxforge models install piper en_US-lessac-medium
voxforge models disk

voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"
voxforge voices list

voxforge say "Hello from VoxForge." --voice Narrator --out hello.wav
cat script.txt | voxforge say --voice Narrator --out chapter.wav

voxforge detect hello.wav
```

Arriving later: `transcribe` (M3), `dub` (M6), `batch` (M9), `serve` (M10).

## Exit codes

Scripts branch on these rather than parsing messages.

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Failure with no more specific code |
| 2 | Usage error (argparse) |
| 3 | No engine available — run `bootstrap.sh` |
| 4 | Model not installed |
| 5 | Voice, take, or model not found |
| 6 | Refused on policy grounds — spec §6 consent or watermarking |
| 7 | Engine crashed or hung; retryable |
| 130 | Interrupted (SIGINT) |

`detect` exits 0 whether or not it finds a watermark. The command answered the
question; "no watermark" is a result, not a failure. Read the `detected` field.

## JSON mode

`--json` puts machine-readable output on **stdout and nothing else** — progress
and diagnostics stay on stderr, so `voxforge --json ... | jq` needs no
filtering. The shape is the same on success and failure, so a script does not
have to work out which one it got before parsing:

```json
{ "ok": false, "error": { "code": "consent_reference_required", "message": "…" } }
```

## Consent

`voices add` requires `--consent`, and `documented_consent` and `licensed`
additionally require `--consent-reference`. That is spec §6.1, and it is
enforced here, in the API, and by a database constraint — three layers, because
the one that matters is the one nothing can route around.
