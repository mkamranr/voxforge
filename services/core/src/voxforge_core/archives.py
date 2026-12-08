"""Zip archives from outside, read within limits (ADR-030).

One guard for every untrusted zip: EPUBs (M9) and ``.voxproj`` files (M10).
Before anything is decompressed it refuses:

- more members than the limit, or a declared total over the limit;
- a member name that is absolute, has a colon (a drive letter, or an NTFS
  stream) or backslash, climbs with ``..``, or is empty;
- a symlink, device or other special file, by the Unix mode in the entry;
- duplicate names, which unpack differently on different tools.

Reading a member is capped at its declared size and at the per-member limit,
so an entry that lies about its size is cut off rather than inflated.
"""

from __future__ import annotations

import stat
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final

__all__ = ["ArchiveRefused", "GuardedArchive", "Limits", "check_member_name"]

_READ_BLOCK: Final = 1024 * 1024


class ArchiveRefused(ValueError):
    """The archive breaks a rule; the message says which, for a user."""


@dataclass(frozen=True, slots=True)
class Limits:
    """How much an archive may hold."""

    members: int = 10_000
    member_bytes: int = 64 * 1024 * 1024
    total_bytes: int = 512 * 1024 * 1024


def check_member_name(name: str) -> str:
    """``name`` if it is a safe relative path inside the archive, else refuse."""
    if not name.strip("/"):
        raise ArchiveRefused("an entry has an empty name")
    if "\\" in name or "\x00" in name:
        raise ArchiveRefused(f"entry {name!r} has a backslash or NUL in its name")
    if name.startswith("/") or ":" in name:
        # A colon is a drive letter, or on NTFS an alternate data stream.
        raise ArchiveRefused(f"entry {name!r} is an absolute path or has a colon")
    # The raw segments: PurePosixPath would quietly drop a "." or an empty one.
    # A trailing slash (a directory entry) leaves one empty last segment.
    segments = name.split("/")
    if name.endswith("/"):
        segments = segments[:-1]
    if any(segment in ("", ".", "..") for segment in segments):
        raise ArchiveRefused(f"entry {name!r} leaves the archive's folder")
    return name


def _is_special(info: zipfile.ZipInfo) -> bool:
    if info.create_system != 3:
        # No Unix mode recorded (Windows tools): a plain file or directory.
        return False
    # Permission bits with no file type (Python's zipfile writes 0o600) are a
    # plain file. Only a type that is set and is not a file or a directory --
    # a symlink, device, pipe or socket -- is refused.
    kind = stat.S_IFMT(info.external_attr >> 16)
    return kind not in (0, stat.S_IFREG, stat.S_IFDIR)


class GuardedArchive:
    """A zip whose every entry has passed the checks above."""

    def __init__(
        self, source: Path | IO[bytes], label: str, limits: Limits | None = None
    ) -> None:
        """Open ``source`` and check every entry; ``label`` names it in errors."""
        self.label = label
        self.limits = limits or Limits()
        try:
            self.zip = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError) as error:
            raise ArchiveRefused(f"{label} is not a valid zip ({error})") from None
        infos = self.zip.infolist()
        if len(infos) > self.limits.members:
            raise ArchiveRefused(f"{label} has {len(infos)} entries; too many")
        total = 0
        names: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            check_member_name(info.filename)
            if _is_special(info):
                raise ArchiveRefused(
                    f"{label}: {info.filename} is a link or special file"
                )
            if info.filename in names:
                raise ArchiveRefused(f"{label}: {info.filename} appears twice")
            if info.file_size > self.limits.member_bytes:
                raise ArchiveRefused(f"{label}: {info.filename} is too large")
            total += info.file_size
            names[info.filename] = info
        if total > self.limits.total_bytes:
            mb = self.limits.total_bytes // (1024 * 1024)
            raise ArchiveRefused(f"{label} unpacks to over {mb} MB; refusing")
        self.entries = {n: i for n, i in names.items() if not i.is_dir()}

    def close(self) -> None:
        """Release the file."""
        self.zip.close()

    def __enter__(self) -> GuardedArchive:
        """Use as a context manager."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close on the way out."""
        self.close()

    @property
    def names(self) -> set[str]:
        """Every file entry's name."""
        return set(self.entries)

    def _info(self, member: str) -> zipfile.ZipInfo:
        info = self.entries.get(member)
        if info is None:
            raise ArchiveRefused(f"{self.label} is missing {member}")
        return info

    def read(self, member: str) -> bytes:
        """One member's bytes, never more than it declared."""
        chunks: list[bytes] = []
        for block in self.stream(member):
            chunks.append(block)
        return b"".join(chunks)

    def stream(self, member: str) -> Iterator[bytes]:
        """One member's bytes in blocks, cut off at its declared size."""
        info = self._info(member)
        remaining = info.file_size
        try:
            with self.zip.open(info) as handle:
                while remaining > 0:
                    block = handle.read(min(_READ_BLOCK, remaining))
                    if not block:
                        break
                    remaining -= len(block)
                    yield block
                if handle.read(1):
                    raise ArchiveRefused(
                        f"{self.label}: {member} is larger than declared"
                    )
        except (zipfile.BadZipFile, OSError, ValueError, EOFError) as error:
            if isinstance(error, ArchiveRefused):
                raise
            raise ArchiveRefused(
                f"{self.label}: cannot read {member} ({error})"
            ) from None
