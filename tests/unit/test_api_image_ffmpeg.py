"""The ffmpeg pin in the api image, held in place by a test (ADR-021).

The image downloads a binary at build time. What makes that acceptable is that
the bytes are named in advance: a dated release, a fixed build, and a SHA-256
per architecture. Each of those can be weakened by an innocent-looking edit --
``latest`` instead of a date, a checksum line dropped "temporarily" -- and the
build would still pass. These tests are what notices.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "services" / "api" / "Dockerfile"
NOTICE = ROOT / "NOTICE"


def _args() -> dict[str, str]:
    text = DOCKERFILE.read_text(encoding="utf-8")
    return dict(re.findall(r"^ARG (FFMPEG_\w+)=(\S+)$", text, flags=re.MULTILINE))


def test_the_release_is_dated_not_a_moving_tag() -> None:
    release = _args()["FFMPEG_RELEASE"]
    assert re.fullmatch(r"autobuild-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}", release), release


def test_the_build_is_a_release_branch_not_master() -> None:
    """``n<version>`` builds are release branches; ``N-`` builds are master."""
    args = _args()
    assert re.fullmatch(
        r"ffmpeg-n\d+\.\d+(\.\d+)?-\d+-g[0-9a-f]+", args["FFMPEG_BUILD"]
    )
    assert args["FFMPEG_BUILD"].startswith(f"ffmpeg-n{args['FFMPEG_SERIES']}")


def test_every_architecture_has_a_checksum() -> None:
    args = _args()
    for arch in ("AMD64", "ARM64"):
        assert re.fullmatch(r"[0-9a-f]{64}", args[f"FFMPEG_SHA256_{arch}"]), arch


def test_the_checksum_is_enforced_not_just_declared() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "hashlib.sha256()" in text
    assert "checksum mismatch" in text


def test_only_the_lgpl_flavour_is_fetched() -> None:
    """ADR-021: the GPL build's extra codecs are obligations bought for nothing."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "-lgpl-" in text
    assert "-gpl-" not in text


def test_the_runtime_image_points_the_lookup_at_it() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg" in text
    assert "VOXFORGE_FFMPEG_DIR=/opt/ffmpeg" in text


def test_notice_names_the_build_that_is_shipped() -> None:
    """A pin bumped without NOTICE would ship a binary the notice does not name."""
    args = _args()
    notice = NOTICE.read_text(encoding="utf-8")
    assert args["FFMPEG_BUILD"] in notice
    assert args["FFMPEG_RELEASE"] in notice
