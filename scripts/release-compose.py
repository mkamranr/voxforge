r"""Write the release copy of compose.yaml (ADR-018).

The release copy is what runs the stack with no checkout: the desktop bundles
it, and each GitHub release attaches it. It is ``compose.yaml`` with every
``build:`` section taken out, so compose can only pull, and with the image
version defaulting to this release rather than to ``dev``:

    uv run python scripts/release-compose.py          # rewrite it
    uv run python scripts/release-compose.py --check  # exit 1 if stale

Everything else -- the loopback publish, the internal engine network, the
hardening -- is carried over unchanged, and tests/unit/test_release.py holds
the copy to that. The file is generated rather than kept by hand so the two
cannot drift; it is committed so a desktop build needs no Python.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "compose.yaml"
TARGET = ROOT / "apps" / "desktop" / "src-tauri" / "resources" / "compose.yaml"

HEADER = """\
# VoxForge {version}, from published images (ADR-018). Generated from the
# repository's compose.yaml by scripts/release-compose.py -- edit that file,
# not this one.
#
#   docker compose -f compose.yaml up -d
#
# Images are pulled from ghcr.io/mkamranr on first start; nothing is built.
# VOXFORGE_VERSION selects another release. Verify an image before pulling it:
#   cosign verify ghcr.io/mkamranr/voxforge-api:{version} \\
#     --certificate-identity-regexp '^https://github.com/mkamranr/voxforge/' \\
#     --certificate-oidc-issuer https://token.actions.githubusercontent.com

"""

_DEV_TAG = re.compile(r"\$\{VOXFORGE_VERSION:-dev\}$")


def app_version() -> str:
    """The release version, from the root ``pyproject.toml``."""
    with (ROOT / "pyproject.toml").open("rb") as handle:
        version = tomllib.load(handle)["project"]["version"]
    return str(version)


def release_compose(source: dict[str, Any], version: str) -> dict[str, Any]:
    """``source`` with no build sections and the version pinned by default."""
    released: dict[str, Any] = {}
    for key, value in source.items():
        # The anchor block is already merged into each service by the loader.
        if key.startswith("x-"):
            continue
        released[key] = value
    services: dict[str, Any] = {}
    for name, service in source["services"].items():
        service = {k: v for k, v in service.items() if k != "build"}
        image = service["image"]
        if not _DEV_TAG.search(image):
            wanted = "${VOXFORGE_VERSION:-dev}"
            raise SystemExit(f"{name}: image {image!r} is not tagged {wanted}")
        service["image"] = _DEV_TAG.sub(f"${{VOXFORGE_VERSION:-{version}}}", image)
        services[name] = service
    released["services"] = services
    return released


class _NoAliases(yaml.SafeDumper):
    """Writes repeated values out in full: a reader should not chase anchors."""

    def ignore_aliases(self, data: Any) -> bool:
        return True


def render(version: str) -> str:
    """The release file's text."""
    source = yaml.safe_load(SOURCE.read_text(encoding="utf-8"))
    body = yaml.dump(
        release_compose(source, version),
        Dumper=_NoAliases,
        sort_keys=False,
        default_flow_style=False,
        width=100,
    )
    return HEADER.format(version=version) + body


def main() -> int:
    """Rewrite the release copy, or with ``--check`` report whether it is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if stale")
    args = parser.parse_args()

    text = render(app_version())
    current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else None
    if args.check:
        if current != text:
            name = TARGET.relative_to(ROOT)
            print(f"{name} is stale: run scripts/release-compose.py")
            return 1
        return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
