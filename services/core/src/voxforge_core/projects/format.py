"""The ``.voxproj`` container: names, JSON and a reproducible zip (ADR-030).

Two exports of an unchanged project are byte-identical. JSON is written with
sorted keys, two-space indents and a trailing newline; entries are written in
sorted order, each with the 1980-01-01 timestamp and the same permissions;
``manifest.json`` comes last, because it carries every other file's sha256.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

__all__ = [
    "AUDIO_NAME",
    "FORMAT_VERSION",
    "KINDS",
    "MANIFEST",
    "MEDIA_NAME",
    "PROJECT",
    "SCRIPT",
    "ArchiveWriter",
    "canonical_json",
    "sha256_file",
]

#: The version this app writes. Older files are migrated forward on import.
FORMAT_VERSION: Final = 1
KINDS: Final = ("dub", "book")
MANIFEST: Final = "manifest.json"
PROJECT: Final = "project.json"
SCRIPT: Final = "script.txt"
#: Rendered pieces, by where the project keeps them and their address.
AUDIO_NAME: Final = re.compile(r"^audio/(speech|fit|rate)/[0-9a-f]{32}\.wav$")
#: Source media and covers, by content.
MEDIA_NAME: Final = re.compile(r"^media/[0-9a-f]{64}(\.[a-z0-9]{1,8})?$")
_TIMESTAMP: Final = (1980, 1, 1, 0, 0, 0)
_BLOCK: Final = 1024 * 1024
#: Compressing audio and video costs time and saves little.
_STORED_PREFIXES: Final = ("audio/", "media/")


def canonical_json(value: Any) -> bytes:
    """The one way JSON is written in a ``.voxproj``, so it diffs."""
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


def _info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_TIMESTAMP)
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    stored = name.startswith(_STORED_PREFIXES)
    info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    return info


@dataclass
class ArchiveWriter:
    """Collects entries, then writes them all, sorted, with the manifest."""

    files: dict[str, bytes | Path] = field(default_factory=dict)

    def add(self, name: str, content: bytes | Path) -> None:
        """Add one entry; a Path is streamed from disk when written."""
        if name in self.files or name == MANIFEST:
            raise ValueError(f"{name} is already in the archive")
        self.files[name] = content

    def add_media(self, source: Path) -> str:
        """Add a media file under its sha256; returns the entry name."""
        digest = sha256_file(source)
        suffix = source.suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
            suffix = ""
        name = f"media/{digest}{suffix}"
        if name not in self.files:
            self.files[name] = source
        return name

    def write(self, target: Path, manifest: Mapping[str, Any]) -> int:
        """Write the archive; returns its size in bytes."""
        hashes: dict[str, str] = {}
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".partial")
        with zipfile.ZipFile(partial, "w", allowZip64=True) as archive:
            for name in sorted(self.files):
                hashes[name] = _write_entry(archive, name, self.files[name])
            complete = {**manifest, "files": hashes}
            archive.writestr(_info(MANIFEST), canonical_json(complete))
        partial.replace(target)
        return target.stat().st_size


def _write_entry(archive: zipfile.ZipFile, name: str, content: bytes | Path) -> str:
    digest = hashlib.sha256()
    with archive.open(_info(name), "w", force_zip64=True) as sink:
        if isinstance(content, bytes):
            digest.update(content)
            sink.write(content)
        else:
            with content.open("rb") as source:
                while block := source.read(_BLOCK):
                    digest.update(block)
                    sink.write(block)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    """A file's sha256, read in blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_BLOCK):
            digest.update(block)
    return digest.hexdigest()
