# `voxforge`

The command-line interface. Scriptable, with JSON output and exit codes that
mean something (spec §3).

Since M5 it is deployed inside the api container, next to the data it reads
(ADR-018). From a checkout, `scripts/voxforge <command>` runs it there. File
arguments must be in `./media`, which the wrapper rewrites to `/media/...`.
The examples below are written as the CLI sees them.

## Commands

| Area | Commands |
|---|---|
| Models | `models list`, `models install`, `models disk` |
| Voices | `voices add`, `voices list` |
| Speech | `say`, `detect` |
| Transcription | `transcribe` |
| Dubbing | `dub`, `dubs list`, `dubs show`, `dubs redub`, `dubs speakers`, `dubs merge-speaker` |
| Books | `narrate`, `books list`, `books show`, `books script`, `books edit`, `books cast`, `books render`, `batch` |
| Jobs | `jobs list`, `jobs show`, `jobs events` |
| Projects | `project export`, `project import` |
| Agents | `agents list`, `agents bind`, `agents unbind`, `mcp` |
| Backend | `serve` |

`voxforge <command> --help` describes each one.

```sh
voxforge models install piper en_US-lessac-medium
voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"

voxforge say "Hello from VoxForge." --voice Narrator --out hello.wav
cat script.txt | voxforge say --voice Narrator --out chapter.wav
voxforge detect hello.wav

voxforge transcribe interview.wav --format srt
voxforge dub interview.mp4 --to de --voice Thorsten --wait
voxforge narrate novel.epub --cast narrator=Narrator --wait
```

**Moving a project to another machine** (ADR-030). `--lean` leaves the
rendered audio out, which makes the file much smaller; the other side renders
it again.

```sh
voxforge project export dub <dub-id> talk.voxproj --lean
voxforge project import talk.voxproj
```

**Giving an agent a voice** (ADR-028). `mcp` serves MCP over stdio for clients
that launch a command, proxied to the running backend. See
[docs/mcp.md](../docs/mcp.md).

```sh
voxforge agents bind claude-code Narrator
voxforge mcp
```

**Running headless** (ADR-029). `serve` runs the backend and its worker in the
foreground with no desktop. `--expose` listens on every interface and requires
`VOXFORGE_API_KEY`. See [docs/api-auth.md](../docs/api-auth.md).

```sh
VOXFORGE_API_KEY=$(openssl rand -hex 32) voxforge serve --expose
```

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
