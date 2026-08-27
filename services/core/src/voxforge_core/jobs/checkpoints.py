"""Checkpoint addressing, and making a stage's output durable before it counts.

ADR-016's invariant is that a stage is marked SUCCEEDED only once its output is
durable. For output that lives in the database that is free -- the store writes
the output and the state in one transaction. For output that lives in a *file*
it is not free at all, and this module is the part that pays for it.

A plain ``write_bytes`` followed by ``complete_stage`` looks correct and is
not: the bytes sit in the page cache, the transaction commits, the machine
loses power, and the resume skips a stage whose file is empty or half written.
That is precisely the failure gap G3 exists to prevent, arrived at through the
filesystem instead of through the database.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from voxforge_core.addressing import content_address

__all__ = ["durable_bytes", "durable_text", "stage_address"]


def stage_address(
    *,
    job_kind: str,
    stage_name: str,
    inputs: Mapping[str, Any],
    scheme_version: int = 1,
) -> str:
    """The content address of one stage's inputs.

    Built on :func:`voxforge_core.addressing.content_address` rather than a
    second hashing scheme, so there is one definition of "the same work" in the
    codebase. The stage's identity is folded into the engine and voice fields;
    they are named for synthesis because that is what M2 needed first, and the
    function only cares that the same inputs give the same digest.

    Anything left out of ``inputs`` is something a change to which will not
    re-run the stage, so a caller should err towards including too much: an
    unnecessary re-render costs time, and a skipped one that should have run
    produces wrong output nobody notices.
    """
    return content_address(
        text=stage_name,
        engine_id=job_kind,
        engine_voice_id=stage_name,
        settings=dict(inputs),
        scheme_version=scheme_version,
    )


def durable_bytes(path: Path, payload: bytes) -> None:
    """Write a file that is either wholly there or wholly absent after a crash.

    Three steps, each load-bearing:

    1. Write to a temporary file beside the target -- *beside*, because rename
       is only atomic within a filesystem, and a temp directory may be on
       another one.
    2. ``fsync`` the file, so the bytes leave the page cache. This is the step
       a plain write skips.

       On macOS this is weaker than it sounds: ``fsync`` hands the data to the
       drive and returns without waiting for the drive's own cache to flush.
       Forcing that needs ``F_FULLFSYNC``, which costs tens of milliseconds per
       call and is not used here. The consequence, stated rather than glossed:
       a completed stage survives a process crash, a ``kill -9``, and a kernel
       panic, but a power cut in the wrong millisecond can still lose it on
       macOS. Gap G3 names ``kill -9``, which is fully covered; if power-loss
       durability is ever required, this is the line to change and the cost is
       measured in docs/benchmarks.md.
    3. ``Path.replace`` over the target, which is atomic, and then ``fsync`` the
       directory so the rename itself survives. Without the second fsync the
       file's contents are durable but the name pointing at them may not be.

    A reader therefore never sees a partial file, and a stage marked complete
    after this call has an output that really exists.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # A distinctive suffix rather than tempfile.mkstemp: the name has to be in
    # the target's directory, and a leftover from a crash should be obviously
    # ours rather than looking like a user's file.
    staging = path.with_name(f".{path.name}.partial")

    descriptor = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        staging.unlink(missing_ok=True)
        raise

    staging.replace(path)

    # Persist the directory entry. Best effort: some filesystems refuse to open
    # a directory for this, and failing the whole write over it would be worse
    # than the small risk of losing a rename in a power cut.
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:  # pragma: no cover - platform dependent
        return
    try:
        os.fsync(dir_fd)
    except OSError:  # pragma: no cover - platform dependent
        pass
    finally:
        os.close(dir_fd)


def durable_text(path: Path, payload: str) -> None:
    """:func:`durable_bytes` for text, always UTF-8."""
    durable_bytes(path, payload.encode("utf-8"))
