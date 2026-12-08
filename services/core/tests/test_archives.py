"""The shared archive guard, against generated archives (ADR-030)."""

from __future__ import annotations

import io
import stat
import zipfile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from voxforge_core.archives import (
    ArchiveRefused,
    GuardedArchive,
    Limits,
    check_member_name,
)

SAFE_PART = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-_."
    ),
    min_size=1,
    max_size=12,
).filter(lambda part: part not in (".", ".."))


def _zip(entries: list[tuple[zipfile.ZipInfo | str, bytes]]) -> io.BytesIO:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for info, data in entries:
            archive.writestr(info, data)
    buffer.seek(0)
    return buffer


@given(st.lists(SAFE_PART, min_size=1, max_size=4))
def test_plain_relative_names_pass(parts: list[str]) -> None:
    name = "/".join(parts)
    assert check_member_name(name) == name


@given(
    st.lists(SAFE_PART, max_size=3),
    st.sampled_from(["..", "/etc", "C:", "a\\b", "", "."]),
    st.lists(SAFE_PART, min_size=1, max_size=3),
)
def test_escaping_names_are_refused(
    before: list[str], bad: str, after: list[str]
) -> None:
    name = "/".join([*before, bad, *after])
    if bad == "/etc" and before:
        name = "/".join([*before, "..", *after])
    with pytest.raises(ArchiveRefused):
        check_member_name(name)


@pytest.mark.parametrize(
    "name", ["/abs.txt", "../up.txt", "a/../../b", "C:/win.txt", "a:stream", "a//b"]
)
def test_an_archive_with_an_escaping_entry_is_refused(name: str) -> None:
    with pytest.raises(ArchiveRefused):
        GuardedArchive(_zip([(name, b"x")]), "t.zip")


def test_a_symlink_entry_is_refused() -> None:
    info = zipfile.ZipInfo("link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ArchiveRefused, match="link"):
        GuardedArchive(_zip([(info, b"/etc/passwd")]), "t.zip")


@pytest.mark.parametrize(
    "mode", [0o600, 0o644, stat.S_IFREG | 0o644, stat.S_IFDIR | 0o755]
)
def test_unix_entries_with_only_permission_bits_are_plain_files(mode: int) -> None:
    # Python's zipfile writes 0o600 with no file-type bits, and marks the entry
    # as made on Unix when it runs there; that is a plain file, not a special
    # one. Windows marks it as made on Windows, which hid this until CI ran.
    info = zipfile.ZipInfo("plain.txt")
    info.create_system = 3
    info.external_attr = mode << 16
    assert GuardedArchive(_zip([(info, b"x")]), "t.zip").names == {"plain.txt"}


@pytest.mark.parametrize(
    "kind", [stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK]
)
def test_device_and_pipe_entries_are_refused(kind: int) -> None:
    info = zipfile.ZipInfo("dev")
    info.create_system = 3
    info.external_attr = (kind | 0o600) << 16
    with pytest.raises(ArchiveRefused, match="special"):
        GuardedArchive(_zip([(info, b"")]), "t.zip")


def test_duplicate_names_are_refused() -> None:
    with pytest.warns(UserWarning):
        buffer = _zip([("a.txt", b"1"), ("a.txt", b"2")])
    with pytest.raises(ArchiveRefused, match="twice"):
        GuardedArchive(buffer, "t.zip")


@settings(max_examples=25)
@given(st.integers(min_value=1, max_value=40))
def test_member_count_limit(count: int) -> None:
    entries: list[tuple[zipfile.ZipInfo | str, bytes]] = [
        (f"f{i}.txt", b"") for i in range(count)
    ]
    limits = Limits(members=20)
    if count > 20:
        with pytest.raises(ArchiveRefused, match="too many"):
            GuardedArchive(_zip(entries), "t.zip", limits)
    else:
        assert len(GuardedArchive(_zip(entries), "t.zip", limits).names) == count


def test_a_bomb_is_refused_before_it_is_inflated() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("zeros.bin", b"\x00" * (4 * 1024 * 1024))
    buffer.seek(0)
    with pytest.raises(ArchiveRefused, match="too large"):
        GuardedArchive(buffer, "t.zip", Limits(member_bytes=1024 * 1024))


def test_total_size_limit() -> None:
    entries: list[tuple[zipfile.ZipInfo | str, bytes]] = [
        (f"f{i}.bin", b"\x00" * 1024) for i in range(8)
    ]
    with pytest.raises(ArchiveRefused, match="unpacks to over"):
        GuardedArchive(_zip(entries), "t.zip", Limits(total_bytes=4 * 1024))


def test_reading_stops_at_the_declared_size() -> None:
    guarded = GuardedArchive(_zip([("a.txt", b"hello")]), "t.zip")
    assert guarded.read("a.txt") == b"hello"
    with pytest.raises(ArchiveRefused, match="missing"):
        guarded.read("b.txt")


def test_not_a_zip() -> None:
    with pytest.raises(ArchiveRefused, match="not a valid zip"):
        GuardedArchive(io.BytesIO(b"plain text"), "t.zip")
