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

# ffmpeg (ADR-021, amended): a dated BtbN LGPL static build, never a "latest"
# tag, checked against a SHA-256 written here. A rebuild that fetches different
# bytes fails rather than shipping them. BtbN prunes old autobuilds, so a stale
# pin fails loudly at build time; bumping it means updating these five values and
# NOTICE together.
ARG FFMPEG_RELEASE=autobuild-2026-11-25-12-41
ARG FFMPEG_BUILD=ffmpeg-n8.1.3-41-ga8029b6528
ARG FFMPEG_SERIES=8.1
ARG FFMPEG_SHA256_AMD64=16367473f103d5c0f58797928a59a1b731b062f3e07ceb3d52d2f9c23fcada8d
ARG FFMPEG_SHA256_ARM64=fceaabc4c341db883784e7ad428c0ac8396c6073958bc6228c7b8a45930f420e

FROM ${UV_IMAGE} AS uv

# --- ffmpeg: download, verify, keep only the two binaries and the licence ----
FROM ${PYTHON_IMAGE} AS ffmpeg
ARG TARGETARCH
ARG FFMPEG_RELEASE
ARG FFMPEG_BUILD
ARG FFMPEG_SERIES
ARG FFMPEG_SHA256_AMD64
ARG FFMPEG_SHA256_ARM64
# Python rather than curl and xz: the slim base has neither, and the stdlib
# does HTTPS, SHA-256 and .tar.xz without adding a package to audit.
RUN python - <<'EOF'
import hashlib, os, sys, tarfile, urllib.request

arch = os.environ["TARGETARCH"]
flavour, digest = {
    "amd64": ("linux64", os.environ["FFMPEG_SHA256_AMD64"]),
    "arm64": ("linuxarm64", os.environ["FFMPEG_SHA256_ARM64"]),
}.get(arch, (None, None))
if flavour is None:
    sys.exit(f"no pinned ffmpeg build for {arch}")

name = f"{os.environ['FFMPEG_BUILD']}-{flavour}-lgpl-{os.environ['FFMPEG_SERIES']}"
url = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/"
    f"{os.environ['FFMPEG_RELEASE']}/{name}.tar.xz"
)
archive = "/tmp/ffmpeg.tar.xz"
urllib.request.urlretrieve(url, archive)

sha = hashlib.sha256()
with open(archive, "rb") as handle:
    for block in iter(lambda: handle.read(1 << 20), b""):
        sha.update(block)
if sha.hexdigest() != digest:
    sys.exit(f"ffmpeg checksum mismatch: {sha.hexdigest()} != {digest}")

os.makedirs("/opt/ffmpeg", exist_ok=True)
with tarfile.open(archive) as tar:
    for member, target in (
        (f"{name}/bin/ffmpeg", "ffmpeg"),
        (f"{name}/bin/ffprobe", "ffprobe"),
        (f"{name}/LICENSE.txt", "LICENSE.txt"),
    ):
        source = tar.extractfile(member)
        if source is None:
            sys.exit(f"{member} missing from {name}")
        path = f"/opt/ffmpeg/{target}"
        with open(path, "wb") as out:
            out.write(source.read())
        os.chmod(path, 0o755 if target != "LICENSE.txt" else 0o644)
EOF
RUN /opt/ffmpeg/ffmpeg -hide_banner -version | head -n 1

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
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg

# Manifests only. The registry reads them to decide what each engine can do and
# where its gateway is; the engine code lives in the engine's own image.
COPY services/engines/piper/manifest.yaml /app/engines/piper/manifest.yaml
COPY services/engines/whisper/manifest.yaml /app/engines/whisper/manifest.yaml
COPY services/engines/opusmt/manifest.yaml /app/engines/opusmt/manifest.yaml
COPY services/engines/demucs/manifest.yaml /app/engines/demucs/manifest.yaml
COPY services/engines/diarize/manifest.yaml /app/engines/diarize/manifest.yaml

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HOME=/data \
    VOXFORGE_RUNTIME=container \
    VOXFORGE_DATA_DIR=/data \
    VOXFORGE_ENGINES_DIR=/app/engines \
    VOXFORGE_FFMPEG_DIR=/opt/ffmpeg \
    VOXFORGE_PORT=8756

USER voxforge
WORKDIR /data
EXPOSE 8756

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['VOXFORGE_PORT'], timeout=4)"]

CMD ["voxforge-api"]
