"""A dub carried to another machine re-renders nothing (ADR-030).

The promise of a full ``.voxproj`` is that the rendered audio travels with
the project: opened in a fresh data directory, a re-dub finds every line
already spoken at its address and speaks none of them. A lean file leaves the
audio behind, so the first re-dub speaks every line once, and the second
speaks nothing.

These run the real dub, redub and export jobs on the worker loop, with the
fake TTS engine behind the real synthesis service; only media and
recognition are stubbed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from redub_support import Project, attach, dubbed_project
from sqlalchemy import Engine as DbEngine

from voxforge_core.archives import Limits
from voxforge_core.config import Settings
from voxforge_core.db import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.jobs.kinds.dub.queueing import REDUB_KIND, enqueue_redub
from voxforge_core.jobs.state import JobState
from voxforge_core.models.catalog import CATALOG
from voxforge_core.models.manager import ModelManager
from voxforge_core.projects import export_project, import_project
from voxforge_core.synthesis import SynthesisService

LIMITS = Limits(members=1000, member_bytes=64 * 1024**2, total_bytes=256 * 1024**2)
FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"


@pytest.fixture
def project(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    tmp_path: Path,
    profile: str,
) -> Project:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"\0" * 2048)
    return dubbed_project(db, settings, service, source, profile)


@pytest.fixture
def elsewhere(tmp_path: Path, manifest: EngineManifest) -> Iterator[Machine]:
    machine = Machine(tmp_path / "elsewhere", manifest)
    yield machine
    machine.service.close()


class Machine:
    """A second data directory: its own database, models and engine."""

    def __init__(self, data_dir: Path, manifest: EngineManifest) -> None:
        """Set up ``data_dir`` as a fresh install with the catalog voice."""
        self.settings = Settings(_env_file=None, data_dir=data_dir)
        self.settings.ensure_data_dirs()
        self.db = create_database_engine(self.settings.database_path)
        Base.metadata.create_all(self.db)
        JobsBase.metadata.create_all(self.db)
        # The same voice model installed, as it would be after setup there.
        models = ModelManager(self.settings.models_dir, self.db)
        spec = CATALOG[0]
        directory = models.install_dir(spec.engine_id, spec.key)
        directory.mkdir(parents=True, exist_ok=True)
        for file in spec.files:
            (directory / file.filename).write_bytes(b"stub")
        self.service = SynthesisService(
            settings=self.settings,
            db=self.db,
            models=models,
            manifest=manifest,
            repo_root=FAKE_DIR,
        )

    def open(self, file: Path) -> Project:
        """Open ``file`` here and attach the dub jobs to it."""
        opened = import_project(self.db, self.settings.data_dir, file, LIMITS)
        assert opened.kind == "dub"
        return attach(self.db, self.settings, self.service, opened.project_id)


def _redub(project: Project) -> list[str]:
    """Re-dub; return the lines that had to be spoken."""
    project.synthesis.spoken.clear()
    enqueue_redub(project.store, project.dub_id)
    ran = project.drain()
    (redub,) = [job for job in ran if job.kind == REDUB_KIND]
    assert redub.state is JobState.SUCCEEDED, redub.error
    return list(project.synthesis.spoken)


def test_a_full_export_re_renders_nothing_elsewhere(
    project: Project, elsewhere: Machine, tmp_path: Path
) -> None:
    file = tmp_path / "clip.voxproj"
    result = export_project(
        project.db, project.settings.data_dir, "dub", project.dub_id, file
    )
    assert result.audio_files > 0

    imported = elsewhere.open(file)
    assert _redub(imported) == []
    track = imported.dub().track_path
    assert track is not None and Path(track).is_file()


def test_a_lean_export_speaks_every_line_once_then_nothing(
    project: Project, elsewhere: Machine, tmp_path: Path
) -> None:
    lines = [s for s in project.segments() if s.fitted_path]
    assert lines
    file = tmp_path / "clip-lean.voxproj"
    export_project(
        project.db, project.settings.data_dir, "dub", project.dub_id, file, lean=True
    )

    imported = elsewhere.open(file)
    assert len(_redub(imported)) == len(lines)
    assert _redub(imported) == []
