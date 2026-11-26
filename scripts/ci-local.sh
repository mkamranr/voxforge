#!/usr/bin/env bash
#
# Everything CI runs, run locally.
#
# The repository has no remote, so .github/workflows/ci.yml has never executed.
# This script is the gate that is actually enforceable here; it deliberately
# runs the same commands in the same order so the two cannot drift silently.
#
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# macOS: xcode-select may point at a removed Xcode. Fall back to the standalone
# Command Line Tools rather than failing with an opaque linker error.
if [ "$(uname -s)" = "Darwin" ] && [ -z "${DEVELOPER_DIR:-}" ]; then
  if ! xcrun --show-sdk-path >/dev/null 2>&1 \
     && [ -d /Library/Developer/CommandLineTools ]; then
    export DEVELOPER_DIR=/Library/Developer/CommandLineTools
    echo "note: xcode-select is broken; using $DEVELOPER_DIR"
  fi
fi

failures=()

step() {
  local name="$1"; shift
  printf '\n\033[1m▸ %s\033[0m\n' "$name"
  if "$@"; then
    printf '\033[32m  ok\033[0m\n'
  else
    printf '\033[31m  FAILED\033[0m\n'
    failures+=("$name")
  fi
}

# --- hygiene ---------------------------------------------------------------
step "file sizes (spec rule 4)"      bash scripts/check-file-size.sh
step "css discipline (§9, ADR-006)"  bash scripts/check-css.sh
step "no OTLP exporter (ADR-017)"    bash scripts/check-no-exporter.sh

# --- python ----------------------------------------------------------------
step "ruff format"                   uv run ruff format --check .
step "ruff lint"                     uv run ruff check .
step "mypy (strict)"                 uv run mypy services/api/src services/core/src services/worker/src cli/src services/engines/gateway/src
step "migrations match models"       uv run pytest services/core/tests/test_migrations.py -q
step "pytest"                        uv run pytest -q

# --- web -------------------------------------------------------------------
step "tsc --noEmit"                  pnpm --recursive typecheck
step "eslint"                        pnpm --recursive lint
step "vitest"                        pnpm --recursive test
step "vite build"                    pnpm --recursive --filter './apps/**' build

# Playwright is opt-in locally. It builds the app and drives a real browser, so
# it costs about a minute; the fast checks above should stay fast enough to run
# constantly. VOXFORGE_E2E=1 includes it, and CI always runs it as its own job.
if [ "${VOXFORGE_E2E:-0}" = "1" ]; then
  step "playwright + axe"              pnpm --filter @voxforge/web exec playwright test
else
  printf '\n\033[1m▸ playwright + axe\033[0m\n'
  printf '\033[33m  skipped (set VOXFORGE_E2E=1 to include; CI always runs it)\033[0m\n'
fi

# --- containers (ADR-018) --------------------------------------------------
# The compose boundary test runs in plain pytest above and needs no Docker.
# Building and running the stack is opt-in locally, like Playwright: it builds
# three images on first use. CI always runs it, on Linux.
if [ "${VOXFORGE_DOCKER_TESTS:-0}" = "1" ]; then
  step "docker compose config"         docker compose config --quiet
  step "container integration"         uv run pytest tests/integration/test_containers.py -q
else
  printf '
[1m▸ container integration[0m
'
  printf '[33m  skipped (set VOXFORGE_DOCKER_TESTS=1 to include; CI always runs it)[0m
'
fi

# --- rust ------------------------------------------------------------------
step "cargo fmt"                     cargo fmt --all -- --check
step "clippy"                        cargo clippy --workspace --all-targets -- -D warnings
step "cargo test"                    cargo test --workspace

# --- result ----------------------------------------------------------------
printf '\n'
if [ ${#failures[@]} -eq 0 ]; then
  printf '\033[32m\033[1mall checks passed\033[0m\n'
  exit 0
fi

printf '\033[31m\033[1m%d check(s) failed:\033[0m\n' "${#failures[@]}"
printf '  - %s\n' "${failures[@]}"
exit 1
