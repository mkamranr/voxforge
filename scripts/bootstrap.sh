#!/usr/bin/env bash
#
# Create the app-owned Python environment.
#
# Idempotent: safe to run on every launch and on every checkout. See
# docs/decisions/ADR-003-python-env-strategy.md for why uv and why an
# app-owned interpreter rather than the system one.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_VERSION="$(tr -d '[:space:]' < .python-version)"

bold() { printf '\033[1m%s\033[0m\n' "$1"; }
warn() { printf '\033[33m%s\033[0m\n' "$1" >&2; }
fail() { printf '\033[31merror: %s\033[0m\n' "$1" >&2; exit 1; }

bold "VoxForge bootstrap"
echo

# ---------------------------------------------------------------------------
# 1. uv must be present. We print the install command rather than piping a
#    remote script into a shell on the user's behalf.
# ---------------------------------------------------------------------------
if ! command -v uv >/dev/null 2>&1; then
  warn "uv is not on PATH."
  echo
  echo "Install it with one of:"
  echo "  macOS / Linux (Homebrew):  brew install uv"
  echo "  macOS / Linux (standalone): curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "  Windows (PowerShell):       irm https://astral.sh/uv/install.ps1 | iex"
  echo "  Any platform (pip):         python3 -m pip install --user uv"
  echo
  fail "uv is required. See docs/decisions/ADR-003-python-env-strategy.md."
fi

echo "  uv           $(uv --version | awk '{print $2}')"

# ---------------------------------------------------------------------------
# 2. Record the system interpreter so we can prove we did not touch it.
# ---------------------------------------------------------------------------
SYSTEM_PYTHON="$(command -v python3 || true)"
if [ -n "$SYSTEM_PYTHON" ]; then
  SYSTEM_PYTHON_VERSION="$("$SYSTEM_PYTHON" --version 2>&1 | awk '{print $2}')"
  echo "  system python $SYSTEM_PYTHON_VERSION  ($SYSTEM_PYTHON)  <- will not be modified"
fi

# ---------------------------------------------------------------------------
# 3. Provision the interpreter and sync the workspace.
# ---------------------------------------------------------------------------
echo
bold "Provisioning CPython ${PYTHON_VERSION} and syncing the workspace"
uv python install "$PYTHON_VERSION"
uv sync --python "$PYTHON_VERSION"

# ---------------------------------------------------------------------------
# 4. Engine environments.
#
# Each engine is a standalone project with its own lockfile and virtual
# environment, not a workspace member (ADR-011). The Piper engine pins
# onnxruntime 1.16.3 and numpy<2 on Intel macOS; a shared environment would
# impose those on the entire backend.
# ---------------------------------------------------------------------------
echo
bold "Provisioning engine environments"
for engine_dir in services/engines/*/; do
  [ -f "${engine_dir}pyproject.toml" ] || continue
  name="$(basename "$engine_dir")"
  echo "  ${name}"
  (cd "$engine_dir" && uv sync --python "$PYTHON_VERSION" --quiet) \
    || fail "could not provision the ${name} engine environment"
done

# ---------------------------------------------------------------------------
# 5. Verify, rather than assume.
# ---------------------------------------------------------------------------
VENV_PYTHON="$(uv run python -c 'import sys; print(sys.executable)')"
VENV_VERSION="$(uv run python -c 'import platform; print(platform.python_version())')"
# sys.prefix, not sys.executable: the venv's python3 is a symlink into uv's
# shared interpreter store, so resolving it points outside the repository.
VENV_PREFIX="$(uv run python -c 'import sys; print(sys.prefix)')"

case "$VENV_PREFIX" in
  "$REPO_ROOT"/*) ;;
  *) fail "venv $VENV_PREFIX is outside the repository" ;;
esac

case "$VENV_VERSION" in
  "$PYTHON_VERSION".*) ;;
  *) fail "expected Python ${PYTHON_VERSION}.x, got $VENV_VERSION" ;;
esac

if [ -n "$SYSTEM_PYTHON" ]; then
  NOW="$("$SYSTEM_PYTHON" --version 2>&1 | awk '{print $2}')"
  [ "$NOW" = "$SYSTEM_PYTHON_VERSION" ] \
    || fail "system python changed from $SYSTEM_PYTHON_VERSION to $NOW"
fi

# Isolation is the point, so it is checked rather than assumed. The backend
# must not have acquired the engine's pinned dependencies.
if [ -x services/engines/piper/.venv/bin/python ]; then
  if uv run python -c "import onnxruntime" 2>/dev/null; then
    warn "onnxruntime is importable from the backend environment."
    warn "The engine boundary (ADR-011) has leaked; check the uv workspace excludes."
  fi
fi

echo
bold "Ready"
echo "  interpreter  $VENV_PYTHON"
echo "  version      $VENV_VERSION"
echo
echo "Next:"
echo "  uv run voxforge-api     # http://127.0.0.1:8756/healthz"
echo "  uv run pytest           # backend tests"
echo "  bash scripts/ci-local.sh  # everything CI runs"
