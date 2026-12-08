# ADR-018 — VoxForge runs on Docker containers

- **Status:** Accepted
- **Date:** 2026-11-26
- **Milestone:** M5
- **Amends:** [ADR-003](ADR-003-python-env-strategy.md), [ADR-011](ADR-011-engine-process-isolation.md)

## Context

VoxForge now has to be deployed on Docker containers, not local virtual
environments. This is a new requirement, not in `SPEC.md`. It replaces three
things that are in place today:

- the app-owned host venv for the backend (ADR-003);
- a host venv for each engine, spawned as a subprocess through
  `EngineManifest.interpreter` (ADR-011);
- the Tauri shell spawning the Python backend as a sidecar.

It lands before dubbing, because dubbing adds three more engines.

## Decision

**docker compose runs one app container plus one container per engine.**

- **App container: backend plus its worker child process.** ADR-015's process
  tree and parent-death pipe are unchanged inside it, and it is the only
  container that opens SQLite.
- **Engine containers: a stdlib-only gateway as the entrypoint.** For each
  TCP connection the gateway spawns the existing engine module and bridges the
  socket to that module's stdin and stdout. Closing the connection kills the
  child. The NDJSON protocol and the engine packages do not change, and
  ADR-011's parent-death guarantee becomes connection-death.
- **Transport seam in the engine supervisor.** `StdioTransport` (host, tests)
  and `SocketTransport` (containers), selected by `VOXFORGE_RUNTIME`.
- **One named volume.** Every container mounts it at `/data`, so file paths in
  protocol messages mean the same thing everywhere.
- **Network exposure.**
  - Only `127.0.0.1` is published on the host.
  - Engines are on an `internal: true` network and publish nothing.
  - The api container is the only one that can download models.
- **Desktop shell.** Tauri connects to the stack, and starts it with
  `docker compose up -d` if it is down.

## Options considered

### A. One container per engine — *chosen*

- **For:**
  - Keeps ADR-011's reason for existing: engines with conflicting NumPy and
    onnxruntime pins never share an environment.
  - GPU access can be granted to individual engines.
  - M10's plugins become "an image plus a manifest" and need no new mechanism.
- **Against:**
  - A new transport and a new gateway.
  - More images to build and pin.
  - Cancellation and crash isolation now depend on the socket lifecycle
    instead of on a pipe.

### B. One all-in-one image

- **For:** Smallest change. The process tree and the stdio transport are
  untouched.
- **Against:**
  - A large image, rebuilt whenever any engine changes.
  - GPU access is all-or-nothing.
  - Plugins would have to be baked into the one image.

### C. Two images: app, and all engines

- **Against:** It has most of B's coupling and most of A's transport cost.

### D. Docker for servers, host venvs for the desktop

- **Against:** Two runtime paths, both maintained and both tested. That
  contradicts the requirement.

## Costs accepted

- **Docker Desktop becomes a prerequisite** on macOS and Windows. That is a
  heavy install for the non-technical user in spec §1's north star. M11's
  onboarding must detect it and guide its installation.
- **No Apple MPS inside containers.** On macOS every engine is CPU-only, so
  spec §1's Apple Silicon latency target rests on CPU.
- **Linux containers do not run on GitHub's macOS and Windows runners.**
  Container integration tests are Linux-only.
- **Data in a named volume is not visible in the host's file browser.**
  Exports need an explicit bind-mounted directory.
- **ADR-003's "managed interpreter on first launch" no longer applies at
  runtime.** Host venvs remain only as a developer convenience for running
  tests.

## As built (M5)

Where the implementation differs from the decision above, and why:

- **One parametrised engine Dockerfile**, `services/engines/Dockerfile` with
  `--build-arg ENGINE=<id>`, not one Dockerfile per engine. Every engine image
  has the same shape, and copies of that shape would drift.
- **No `compose.cuda.yaml` yet.** An override granting a GPU to images built on
  `python:slim` would be a false claim: there are no CUDA libraries in them,
  and Tier 0 is CPU-only. GPU images arrive with the Tier-1 engines that can
  use them (M10). Shipping a GPU switch before then would be advertising a
  capability nothing has.
- **A host file can reach the containers only through `./media`**, mounted
  read-only at `/media`. `/v1/transcribe` still takes a path, and in the
  container runtime that means a path inside the container. Upload routes
  arrive with dubbing (M6), which needs them for video anyway.
- **Side-channel files moved to `Settings.scratch_dir`** on the shared volume.
  Synthesis and dictation previously used the system temporary directory, which
  in the container runtime is visible only to the backend's container. That bug
  would have failed every synthesis behind a gateway, and a test now asserts the
  location.
- **A packaged desktop app needs a repository checkout** (or
  `VOXFORGE_COMPOSE_FILE`) until M9 publishes images, because compose builds
  them from source. The shell reports "no compose file" instead of
  surfacing a docker error.


## Amendment (M10) — published images

- **Date:** 2026-12-08
- **Status:** Accepted, replaces "a packaged desktop app needs a repository
  checkout" above

The images are published to the GitHub Container Registry as
`ghcr.io/mkamranr/voxforge-api` and `ghcr.io/mkamranr/voxforge-engine-<name>`,
one tag per release (`1.2.3`) and none floating: no `latest`, so a stack
never changes under a user who did not upgrade.

- **Architectures:** `linux/amd64` and `linux/arm64`, each built natively
  (`ubuntu-24.04`, `ubuntu-24.04-arm`) and merged into one manifest list. No
  QEMU emulation: it is slow, and a wheel that only fails natively would pass.
  An engine whose dependencies have no arm64 build is published amd64-only,
  and the README's table says which.
- **Trust:** every image carries build provenance and an SBOM attestation and
  is signed with cosign keyless (GitHub's OIDC identity). `docs/install-docker.md`
  shows how to verify a signature before pulling.
- **When:** a separate `release.yml`, run by a `v*` tag only; CI never pushes.
  It can be dry-run on a branch, building everything and pushing nothing.
- **Compose:** each service names its published image with
  `${VOXFORGE_VERSION}` and keeps its `build:` section, with `pull_policy:
  missing`. A checkout still builds from source; a machine with only the
  compose file pulls.
- **The desktop:** the Tauri bundle carries `compose.yaml` as a resource and
  finds it before looking for a checkout, so a packaged app runs the stack
  from GHCR. `VOXFORGE_COMPOSE_FILE` still overrides both.
  - *As built (M10 step 8):* the bundled file is the release copy, with no
    `build:` sections and the image tag pinned to the app's version. It is
    generated by `scripts/release-compose.py`, committed, and checked current
    by `tests/unit/test_release.py`, and each GitHub release attaches it.
    A *debug* build looks in the checkout first, because `tauri dev` is for
    testing the code at hand, not the last release. When the bundled file is
    the one started, the shell sets `VOXFORGE_MEDIA_DIR` to a `media` folder
    in its own data directory, since the file's `./media` default would
    resolve inside the install directory.

Still CPU-only: GPU images wait for engines that use a GPU (M11).
