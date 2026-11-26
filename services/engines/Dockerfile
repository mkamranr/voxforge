# syntax=docker/dockerfile:1.7
#
# One engine per image, behind the gateway (ADR-018). Parametrised by ENGINE
# rather than copied per engine: every engine image has the same shape -- its
# own locked environment, the stdlib-only gateway, an unprivileged user -- and
# copies of that shape would drift.
#
# Build from the repository root:
#   docker build -f services/engines/Dockerfile --build-arg ENGINE=piper -t voxforge/engine-piper .

ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.22@sha256:16b63af0e7342dd372da9ca989ea9fa542fc68f4640972d59a8450a5240fe42e

FROM ${UV_IMAGE} AS uv

# --- build: the engine's own environment, from its own lockfile --------------
FROM ${PYTHON_IMAGE} AS build
ARG ENGINE
RUN test -n "${ENGINE}" || (echo "ENGINE build arg is required" >&2; exit 1)
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src

COPY services/engines/${ENGINE}/pyproject.toml services/engines/${ENGINE}/uv.lock services/engines/${ENGINE}/README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/engines/${ENGINE}/src ./src
RUN uv sync --frozen --no-dev --no-editable

# --- runtime -----------------------------------------------------------------
FROM ${PYTHON_IMAGE}
ARG ENGINE

# The same uid as the api image: both write the shared /data volume.
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /data voxforge \
 && mkdir -p /data \
 && chown voxforge:voxforge /data

COPY --from=build /opt/venv /opt/venv
# Copied as source rather than installed: it has no dependencies, and keeping
# it out of the engine's environment keeps that environment exactly what the
# engine's lockfile says.
COPY services/engines/gateway/src/voxforge_engine_gateway /opt/gateway/voxforge_engine_gateway

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/opt/gateway \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    VOXFORGE_RUNTIME=container \
    VOXFORGE_ENGINE_MODULE=voxforge_engine_${ENGINE}

USER voxforge
WORKDIR /data
EXPOSE 7700

# The probe is answered by the gateway itself and spawns no engine, so a health
# check every ten seconds never loads a model.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-m", "voxforge_engine_gateway", "--check"]

# Exec form, no shell: the gateway reads its module from VOXFORGE_ENGINE_MODULE.
CMD ["python", "-m", "voxforge_engine_gateway"]
