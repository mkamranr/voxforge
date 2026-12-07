"""A worker for the redub kill test: dub, then die halfway through a patch.

Run as a subprocess by test_redub_kill_and_resume.py, with one argument:

``drain``
    Run queued jobs until there are none, then exit.
``die-in-patch``
    Run the next job, but when the patch stage starts writing the track,
    write garbage where the rebuilt lines go, say ``patching``, and wait to
    be killed. That is the worst state a real kill can leave: a marker on
    disk, a region half-written, and no address recorded.

The stand-ins for ffmpeg, ASR, MT and synthesis are slow_dub_worker's, so the
job definitions, the stages, the store and the worker loop are all real.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from slow_dub_worker import EchoTranslator, FastMedia, FastTranscription, SlowSynthesis

from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.kinds.dub import patch_stage
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_worker.loop import WorkerLoop

#: A canonical PCM header: write_timeline writes no other chunks.
DATA_OFFSET = 44
BYTES_PER_FRAME = 2


class StoppableMedia(FastMedia):
    """The export stage hands mux a stop check; these stand-ins finish fast."""

    def mux(  # type: ignore[override]
        self, *args: Any, should_stop: Callable[[], bool] | None = None, **kw: Any
    ) -> None:
        super().mux(*args, **kw)


def _die_in_patch(real: Callable[..., Any]) -> Callable[..., Any]:
    def patch_track(path: Path, *, slots: Any, rewrite: set[int], **_kw: Any) -> Any:
        with path.open("r+b") as handle:
            for slot in slots:
                if slot.line.index in rewrite:
                    handle.seek(DATA_OFFSET + slot.frame * BYTES_PER_FRAME)
                    handle.write(b"\x7f" * (slot.line.frames * BYTES_PER_FRAME // 2))
            handle.flush()
            os.fsync(handle.fileno())
        print("patching", flush=True)
        time.sleep(120)
        return real(path, slots=slots, rewrite=rewrite, **_kw)  # pragma: no cover

    return patch_track


def main(mode: str) -> int:
    settings = Settings(_env_file=None, data_dir=Path(os.environ["VOXFORGE_DATA_DIR"]))
    settings.ensure_data_dirs()
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)

    services = dub.DubServices(
        media=StoppableMedia(),  # type: ignore[arg-type]
        transcription=FastTranscription(settings.data_dir / "asr.log"),  # type: ignore[arg-type]
        db=engine,
        translator=EchoTranslator(),
        synthesis=SlowSynthesis(settings, settings.data_dir / "renders.log"),  # type: ignore[arg-type]
    )
    registry = JobRegistry()
    registry.register(dub.definition(services))
    registry.register(dub.redub_definition(services))
    registry.register(dub.export_definition(services))
    store = JobStore(engine)
    loop = WorkerLoop(store, registry, settings.data_dir)

    if mode == "die-in-patch":
        patch_stage.patch_track = _die_in_patch(patch_stage.patch_track)  # type: ignore[assignment]
        print("ready", flush=True)
        loop.run_once()
        return 1  # pragma: no cover - the test kills us first

    print("ready", flush=True)
    for _ in range(20):
        if not store.list_jobs(states=[JobState.QUEUED]):
            return 0
        loop.run_once()
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
