#!/usr/bin/env bash
#
# Start the backend stack in Docker and the Vite dev server, without the Tauri
# shell. Useful for UI work in a real browser with real devtools.
#
# The backend runs as containers (ADR-018): `docker compose up` builds the api
# image and one image per engine on first use, which takes a few minutes, then
# reuses them. Vite proxies /healthz and /v1 to the published loopback port.
#
# The stack is left running when this script exits, because rebuilding it per
# session would make UI work slow for no gain. Stop it with
# `docker compose stop`; `docker compose down -v` also deletes its data.
#
# For the full desktop experience use `pnpm tauri dev`, which starts the same
# stack if it is not already up.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker is not installed. See docs/install-docker.md." >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "error: docker is installed but its daemon is not running." >&2
  exit 1
fi

docker compose up --detach --build --wait

cleanup() {
  # Only the dev server; the stack outlives this script on purpose.
  jobs -p | while read -r pid; do kill "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT INT TERM

pnpm --filter @voxforge/web dev &

wait
