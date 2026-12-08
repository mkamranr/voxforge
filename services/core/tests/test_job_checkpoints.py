"""Stage addressing, and output that is durable before a stage counts as done.

The file half of ADR-016's write-then-mark invariant. The database half is free
-- one transaction -- so this is where the invariant can actually be broken.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from voxforge_core.jobs.checkpoints import durable_bytes, durable_text, stage_address

# -- addressing ---------------------------------------------------------------


def test_the_same_inputs_give_the_same_address() -> None:
    first = stage_address(job_kind="dub", stage_name="render", inputs={"text": "hi"})
    second = stage_address(job_kind="dub", stage_name="render", inputs={"text": "hi"})
    assert first == second


def test_key_order_does_not_change_the_address() -> None:
    """Two dictionaries that differ only in insertion order are the same work."""
    first = stage_address(job_kind="dub", stage_name="render", inputs={"a": 1, "b": 2})
    second = stage_address(job_kind="dub", stage_name="render", inputs={"b": 2, "a": 1})
    assert first == second


@pytest.mark.parametrize(
    ("field", "value"),
    [("job_kind", "transcribe"), ("stage_name", "align")],
)
def test_a_different_stage_is_a_different_address(field: str, value: str) -> None:
    """Otherwise one stage's checkpoint would satisfy another's."""
    base = {"job_kind": "dub", "stage_name": "render", "inputs": {"text": "hi"}}
    assert stage_address(**base) != stage_address(**{**base, field: value})


def test_changing_an_input_changes_the_address() -> None:
    """This is what makes a stage re-run when its inputs move (gap G1)."""
    before = stage_address(job_kind="dub", stage_name="render", inputs={"text": "hi"})
    after = stage_address(job_kind="dub", stage_name="render", inputs={"text": "ho"})
    assert before != after


def test_bumping_the_scheme_invalidates_every_address() -> None:
    """Addresses computed under different rules are not comparable."""
    first = stage_address(job_kind="dub", stage_name="r", inputs={}, scheme_version=1)
    second = stage_address(job_kind="dub", stage_name="r", inputs={}, scheme_version=2)
    assert first != second


# -- durable writes -----------------------------------------------------------


def test_the_payload_lands(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "take.wav"
    durable_bytes(target, b"audio")

    assert target.read_bytes() == b"audio"


def test_no_staging_file_is_left_behind(tmp_path: Path) -> None:
    """A leftover would accumulate one per generation, invisibly."""
    target = tmp_path / "take.wav"
    durable_bytes(target, b"audio")

    assert [entry.name for entry in tmp_path.iterdir()] == ["take.wav"]


def test_overwriting_replaces_the_contents(tmp_path: Path) -> None:
    target = tmp_path / "take.wav"
    durable_bytes(target, b"first")
    durable_bytes(target, b"second")

    assert target.read_bytes() == b"second"


def test_a_failed_write_leaves_the_previous_file_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case the whole module exists for.

    A stage that fails part-way must not leave a truncated file where a good
    one was. With a plain write it would: the target is opened for truncation
    before the new bytes arrive, so the old output is destroyed before the new
    one is known to be complete.
    """
    target = tmp_path / "take.wav"
    durable_bytes(target, b"the good output")

    def explode(_fd: int) -> None:
        raise OSError("disk went away")

    monkeypatch.setattr(os, "fsync", explode)

    with pytest.raises(OSError, match="disk went away"):
        durable_bytes(target, b"half a file")

    assert target.read_bytes() == b"the good output"
    assert [entry.name for entry in tmp_path.iterdir()] == ["take.wav"]


def test_a_failed_first_write_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No target, and no staging file pretending to be one."""
    target = tmp_path / "take.wav"

    def explode(_fd: int) -> None:
        raise OSError("disk went away")

    monkeypatch.setattr(os, "fsync", explode)

    with pytest.raises(OSError):
        durable_bytes(target, b"anything")

    assert list(tmp_path.iterdir()) == []


def test_the_staging_file_lives_beside_the_target(tmp_path: Path) -> None:
    """Rename is atomic only within a filesystem.

    A staging file in a temp directory could be on another one, where the
    rename degrades to a copy -- which is exactly the non-atomic write this
    replaces.
    """
    seen: list[Path] = []
    target = tmp_path / "sub" / "take.wav"

    real_replace = Path.replace

    def spy(self: Path, other: object) -> Path:
        seen.append(self)
        return real_replace(self, other)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "replace", spy)
        durable_bytes(target, b"audio")

    assert seen and seen[0].parent == target.parent


def test_text_is_written_as_utf8(tmp_path: Path) -> None:
    target = tmp_path / "transcript.txt"
    durable_text(target, "مرحبا")

    assert target.read_text(encoding="utf-8") == "مرحبا"
    assert target.read_bytes() == "مرحبا".encode()


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has ACLs, not POSIX mode bits"
)
def test_the_file_is_not_world_writable(tmp_path: Path) -> None:
    """Takes can carry someone's voice. Default to the narrower mode."""
    target = tmp_path / "take.wav"
    durable_bytes(target, b"audio")

    assert target.stat().st_mode & 0o022 == 0
