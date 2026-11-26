# syntax=docker/dockerfile:1.7
#
# The app container: FastAPI backend, its job worker (a child process, ADR-015),
# the core library, and the CLI. Engines are *not* here -- each runs in its own
# container behind the gateway (ADR-018), so this image carries their manifests
# and nothing else of theirs.
#
# Build from the repository root:
#   docker build -f services/api/Dockerfile -t voxforge/api .

# Pinned by digest, not tag: a tag is a pointer that moves, and a rebuild that
# silently picks up a different base is a rebuild nobody reviewed.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.22@sha256:16b63af0e7342dd372da9ca989ea9fa542fc68f4640972d59a8450a5240fe42e

FROM ${UV_IMAGE} AS uv

# --- build: resolve the workspace from uv.lock into /opt/venv ----------------
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src

# Metadata first, so dependency installation is a cached layer that survives
# source edits.
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY services/api/pyproject.toml services/api/README.md services/api/
COPY services/core/pyproject.toml services/core/README.md services/core/
COPY services/worker/pyproject.toml services/worker/README.md services/worker/
COPY cli/pyproject.toml cli/README.md cli/
RUN uv sync --frozen --no-dev --no-install-workspace

COPY services/api/src services/api/src
COPY services/core/src services/core/src
COPY services/worker/src services/worker/src
COPY cli/src cli/src
# Non-editable: the runtime image gets installed packages, not a source tree.
RUN uv sync --frozen --no-dev --no-editable

# --- runtime -----------------------------------------------------------------
FROM ${PYTHON_IMAGE}

# One fixed, unprivileged uid shared by every VoxForge image. The named volume
# takes its ownership from whichever image mounts it first, so the uids must
# agree or the second container cannot write to /data.
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /data voxforge \
 && mkdir -p /data /media \
 && chown voxforge:voxforge /data

COPY --from=build /opt/venv /opt/venv

# Manifests only. The registry reads them to decide what each engine can do and
# where its gateway is; the engine code lives in the engine's own image.
COPY services/engines/piper/manifest.yaml /app/engines/piper/manifest.yaml
COPY services/engines/whisper/manifest.yaml /app/engines/whisper/manifest.yaml

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HOME=/data \
    VOXFORGE_RUNTIME=container \
    VOXFORGE_DATA_DIR=/data \
    VOXFORGE_ENGINES_DIR=/app/engines \
    VOXFORGE_PORT=8756

USER voxforge
WORKDIR /data
EXPOSE 8756

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['VOXFORGE_PORT'], timeout=4)"]

CMD ["voxforge-api"]
