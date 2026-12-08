# Running VoxForge on Docker

Since M5, VoxForge's backend runs as Docker containers
([ADR-018](decisions/ADR-018-containerised-runtime.md)). There is one container
for the backend and its job worker, and one per speech engine. The desktop app
connects to them and starts them if they are not running.

## What you need

| | |
|---|---|
| macOS / Windows | [Docker Desktop](https://docs.docker.com/desktop/) 4.30+ (Compose v2 included) |
| Linux | Docker Engine 24+ with the Compose v2 plugin (`docker compose version`) |
| Disk | several GB for the images (not yet measured), plus the models you install (~300 MB for both Tier-0 models) |
| Memory | 8 GB total. On Docker Desktop, give the VM at least 4 GB |

**On macOS everything runs on the CPU.** Containers cannot reach Apple's GPU
(Metal/MPS), so even an Apple Silicon Mac gets no acceleration inside Docker.
Tier 0 is CPU-only anyway. ADR-018 records this cost.

## First run

From a checkout of the repository:

```sh
docker compose up -d          # first run builds the images: a few minutes
docker compose ps             # api, and one container per engine
curl http://127.0.0.1:8756/healthz
```

Install the models and make a voice. `scripts/voxforge` runs the CLI inside the
api container, which is where the data lives:

```sh
scripts/voxforge models install piper en_US-lessac-medium
scripts/voxforge models install whisper base
scripts/voxforge voices add Narrator --model en_US-lessac-medium \
  --consent licensed --consent-reference "Blizzard Challenge 2011 corpus"
scripts/voxforge say "Hello from VoxForge." --voice Narrator
```

Then open the desktop app (`pnpm tauri dev`) or the UI in a browser
(`bash scripts/dev.sh`).

## Without a checkout

Each release publishes its images to GitHub's container registry as
`ghcr.io/mkamranr/voxforge-*`, for `linux/amd64` and `linux/arm64`, and
attaches a `compose.yaml` that uses them and builds nothing. The packaged
desktop app carries the same file and starts it on its own.

Download `compose.yaml` from the
[latest release](https://github.com/mkamranr/voxforge/releases/latest), then:

```sh
docker compose -f compose.yaml up -d      # pulls the release's images on first start
```

`VOXFORGE_VERSION` selects another release. The images are signed with
cosign, without long-lived keys: the signature names the workflow and the tag
that built them. To verify one before pulling it:

```sh
cosign verify ghcr.io/mkamranr/voxforge-api:0.1.0 \
  --certificate-identity-regexp '^https://github.com/mkamranr/voxforge/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Each image also carries an SBOM and build provenance.

## Reaching it from another device

`compose.headless.yaml` publishes the backend on every interface and turns on
the access gates: every request then needs the API key or, for using the
studio rather than administering it, a share PIN.

```sh
VOXFORGE_API_KEY=$(openssl rand -hex 32) \
  docker compose -f compose.yaml -f compose.headless.yaml up -d
```

See [Access and sharing](api-auth.md) for what each credential reaches, and
put TLS in front before it crosses a network you do not control.

## Your files

The containers can see exactly one folder on your machine: `./media` (or
whatever `VOXFORGE_MEDIA_DIR` points at), mounted **read-only** at `/media`.
`scripts/voxforge` rewrites paths inside that folder for you:

```sh
cp ~/Recordings/interview.wav media/
scripts/voxforge transcribe media/interview.wav --format srt
```

Files anywhere else are invisible to the containers, and the CLI says "no such
file". That is deliberate: the backend cannot read your home directory.

### Dubbing a video

From the media folder, with the CLI:

```sh
cp ~/Videos/talk.mp4 media/
scripts/voxforge models install opusmt en-de
scripts/voxforge models install piper de_DE-thorsten-medium
scripts/voxforge voices add Thorsten --model de_DE-thorsten-medium \
  --consent licensed --consent-reference "Thorsten-Voice, CC0"
scripts/voxforge dub media/talk.mp4 --to de --voice Thorsten --wait
```

Leave out `--voice` and the dub makes subtitles only. Add `--separate` to keep
the music and effects under the new voice; that needs the separation profile
(`docker compose --profile separation up -d engine-demucs`) and is slow.

Or over HTTP, from anywhere, with no media folder involved:

```sh
curl -F file=@talk.mp4 http://127.0.0.1:8756/v1/dubs/uploads   # -> source_path
curl -H 'content-type: application/json' http://127.0.0.1:8756/v1/dubs \
  -d '{"source_path": "<source_path>", "target_language": "de", "voice_profile_id": "<id>"}'
curl -o talk.de.mp4 http://127.0.0.1:8756/v1/dubs/<dub id>/output
curl -o talk.de.srt http://127.0.0.1:8756/v1/dubs/<dub id>/subtitles
```

Uploads are capped at 8 GiB (`VOXFORGE_MAX_UPLOAD_BYTES`). The finished file has
a provenance manifest at `…/output/provenance`.

Everything VoxForge stores lives in a Docker volume named `voxforge_voxforge-data`:
the database, models, takes, and logs. A volume rather than a host folder,
because on macOS and Windows host folders are slow inside containers and SQLite
cannot lock files on them reliably. To copy a take out:

```sh
docker compose cp api:/data/takes/<take-id>.wav .
```

## Configuration

Set these in your environment or in a `.env` file next to `compose.yaml`:

| Variable | Default | |
|---|---|---|
| `VOXFORGE_PORT` | `8756` | The loopback port the backend is published on |
| `VOXFORGE_MEDIA_DIR` | `./media` | The host folder mounted read-only at `/media` |
| `VOXFORGE_OBSERVABILITY` | `false` | `/metrics` and traces (ADR-017). Nothing is ever transmitted |
| `VOXFORGE_JSON_LOGS` | `false` | Structured logs in `docker compose logs` |
| `VOXFORGE_VERSION` | `dev` in a checkout, the release in the release file | Which image tag compose runs |
| `VOXFORGE_COMPOSE_FILE` | the bundled file, else the checkout's | Which stack the desktop app starts |
| `VOXFORGE_API_KEY` | unset | Required by `compose.headless.yaml`; at least 32 characters ([access](api-auth.md)) |
| `VOXFORGE_VOICE_ALIASES` | `{}` | OpenAI voice names mapped to profiles ([OpenAI API](api-openai.md)) |
| `VOXFORGE_STOP_ON_QUIT` | unset | `1` makes the desktop app stop the stack it started when its window closes |

## What is and is not exposed

- The backend is published on **127.0.0.1 only**. Other machines on your
  network cannot reach it. `tests/unit/test_compose.py` fails the build if
  `compose.yaml` ever publishes anything wider. Only `compose.headless.yaml`
  widens it, and it turns the access gates on with it.
- Engines publish **no ports** and sit on a network with **no route out**. Only
  the api container can reach the internet, for model downloads and the
  optional transcript-cleanup endpoint (ADR-014). Dubbing's reflect and adapt
  passes use that same endpoint when it is enabled.
- **A local LLM server is not at `127.0.0.1` from inside a container.**
  `127.0.0.1` there is the container itself. To use Ollama or LM Studio on
  your machine as the endpoint, point it at `http://host.docker.internal:<port>/v1`
  on Docker Desktop. ADR-014's classifier files that name under "this
  network" rather than "this machine" (it ends in `.internal`), so the
  acknowledgement mentions the network. That is conservative but correct:
  from inside the container, the name is not loopback.
- Every container runs as an unprivileged user (uid 10001) with all Linux
  capabilities dropped and a read-only root filesystem.

## Day to day

```sh
docker compose stop           # stop; keeps all data
docker compose start          # start again
docker compose logs -f api    # what the backend is saying
docker compose up -d --build  # after pulling new code
```

## Removing everything

```sh
docker compose down -v --rmi local
```

That removes the containers, the images built from this repository, and the
**data volume**: models, voices, takes, and the job history. Without `-v` the
data volume is kept. Images pulled from the registry are removed with
`--rmi all` instead.

## Troubleshooting

| Symptom | Cause |
|---|---|
| App says "Docker is not installed" | `docker` is not on `PATH`. Install Docker Desktop, then retry |
| App says "Docker is installed but not running" | Start Docker Desktop. The daemon must be up before the app can start the stack |
| App says "No compose file was found" | A build without the bundled file, outside a checkout. Set `VOXFORGE_COMPOSE_FILE` to a `compose.yaml` |
| `401` with "this backend is shared" | The stack is exposed. Send the API key or the share PIN ([access](api-auth.md)) |
| `port is already allocated` | Something else is using 8756. Set `VOXFORGE_PORT` to another port |
| `engine 'piper' ... cannot reach the engine gateway` | The engine container is down. Run `docker compose ps`, then `docker compose logs engine-piper` |
| CLI says "no such file" for a file you can see | The file is outside the media folder. Copy it into `./media` |
