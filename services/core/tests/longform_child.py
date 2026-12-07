"""A worker process for the ``kill -9`` test in test_longform_integration.py.

Run as ``python longform_child.py <data_dir> <delay_seconds>``. It runs one
pass of the real worker loop over the database in ``data_dir``, with the fake
TTS engine, and prints ``spoke <text>`` after each paragraph is spoken and
then sleeps ``delay_seconds``, so the parent can kill it mid-render at a
moment it knows about.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from voxforge_core.config import Settings
from voxforge_core.db.base import create_database_engine
from voxforge_core.engines.manifest import Capabilities, EngineManifest
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import narrate
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.service import MediaService
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisPlan, SynthesisService
from voxforge_worker.loop import WorkerLoop

FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"


class Slow:
    """The real service, announcing each paragraph and then dawdling."""

    def __init__(self, inner: SynthesisService, delay: float) -> None:
        """Wrap ``inner``, sleeping ``delay`` seconds after each paragraph."""
        self.inner = inner
        self.delay = delay

    def __getattr__(self, name: str) -> object:
        """Everything else is the real service's."""
        return getattr(self.inner, name)

    def render_one(self, plan: SynthesisPlan, text: str) -> object:
        audio = self.inner.render_one(plan, text)
        print(f"spoke {text}", flush=True)
        time.sleep(self.delay)
        return audio


def main(data_dir: Path, delay: float) -> None:
    settings = Settings(_env_file=None, data_dir=data_dir)
    db = create_database_engine(settings.database_path)
    manifest = EngineManifest(
        id="piper",
        kind="tts",
        languages=("en",),
        supports=Capabilities(),
        devices=("cpu",),
        platforms=("darwin-x86_64", "darwin-arm64", "linux-x86_64", "windows-x86_64"),
        license="GPL-3.0-or-later",
        interpreter=sys.executable,
        worker_module="tts_worker",
        source_dir=FAKE_DIR,
    )
    synthesis = SynthesisService(
        settings=settings,
        db=db,
        models=ModelManager(settings.models_dir, db),
        manifest=manifest,
        repo_root=FAKE_DIR,
    )
    registry = JobRegistry()
    registry.register(
        narrate.definition(
            narrate.NarrateServices(
                db=db,
                media=MediaService(None),
                synthesis=Slow(synthesis, delay),  # type: ignore[arg-type]
            )
        )
    )
    print("ready", flush=True)
    WorkerLoop(JobStore(db), registry, settings.data_dir).run_once()


if __name__ == "__main__":
    main(Path(sys.argv[1]), float(sys.argv[2]))
