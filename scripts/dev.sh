#!/usr/bin/env bash
#
# Start the backend and the Vite dev server together, without the Tauri shell.
# Useful for UI work in a real browser with real devtools.
#
# For the full desktop experience use `pnpm tauri dev`, which also spawns the
# backend and manages its lifetime.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [ ! -x .venv/bin/voxforge-api ]; then
  echo "error: run 'bash scripts/bootstrap.sh' first" >&2
  exit 1
fi

cleanup() {
  # Kill the whole process group so neither server is left behind.
  jobs -p | while read -r pid; do kill "$pid" 2>/dev/null || true; done
}
trap cleanup EXIT INT TERM

uv run voxforge-api &
pnpm --filter @voxforge/web dev &

wait
