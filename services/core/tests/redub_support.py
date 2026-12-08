"""A dubbed project to re-dub, and a worker to drain the queue.

Shared by the redub and export tests. Each test starts from a finished dub
(two lines, a kept track) and changes something, which is what a re-dub is
for.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dub_support import (
    AUDIO,
    VIDEO,
    Counting,
    StubMedia,
    StubTranscription,
    StubTranslator,
    submit,
)
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.records import JobRecord
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.probe import MediaProbe
from voxforge_core.synthesis import SynthesisService
from voxforge_core.translation.chain import Reviewer
from voxforge_worker.loop import WorkerLoop

DURATION_S = 8.0


@dataclass
class Project:
    """A finished dub and everything recording what happens to it next."""

    dub_id: str
    store: JobStore
    registry: JobRegistry
    media: StubMedia
    transcription: StubTranscription
    translator: StubTranslator
    synthesis: Counting
    settings: Settings
    db: DbEngine

    def drain(self) -> list[JobRecord]:
        """Run queued jobs until there are none; return them in run order."""
        loop = WorkerLoop(self.store, self.registry, self.settings.data_dir)
        ran: list[JobRecord] = []
        for _ in range(20):
            queued = self.store.list_jobs(states=[JobState.QUEUED])
            if not queued:
                return ran
            before = {job.id for job in queued}
            loop.run_once()
            for job_id in before:
                job = self.store.get(job_id)
                if job is not None and job.state is not JobState.QUEUED:
                    ran.append(job)
        raise AssertionError("the queue never drained")

    def segments(self) -> list[DubSegment]:
        """The project's lines as stored now, detached from any session."""
        with session_scope(self.db) as session:
            row = session.get(Dub, self.dub_id)
            assert row is not None
            lines = list(row.segments)
            session.expunge_all()
            return lines

    def dub(self) -> Dub:
        """The project row as stored now."""
        with session_scope(self.db) as session:
            row = session.get(Dub, self.dub_id)
            assert row is not None
            session.expunge(row)
            return row

    def edit(self, index: int, **fields: object) -> None:
        """Change one line as the review screen would."""
        with session_scope(self.db) as session:
            row = session.get(Dub, self.dub_id)
            assert row is not None
            segment = row.segments[index]
            for key, value in fields.items():
                setattr(segment, key, value)
            if "adapted_text" in fields:
                segment.edited = True


def attach(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    dub_id: str,
    reviewer: Reviewer | None = None,
) -> Project:
    """Wire the dub, redub and export jobs to ``dub_id``, with stubbed media.

    Nothing is run: a project that was imported rather than dubbed here is
    attached the same way, and is then re-dubbed like any other.
    """
    media = StubMedia(
        probe_result=MediaProbe(duration_s=DURATION_S, audio=(AUDIO,), video=(VIDEO,))
    )
    transcription = StubTranscription()
    translator = StubTranslator(prefix="EN:")
    synthesis = Counting(service)
    services = dub.DubServices(
        media=media,  # type: ignore[arg-type]
        transcription=transcription,  # type: ignore[arg-type]
        db=db,
        translator=translator,
        reviewer=reviewer,
        synthesis=synthesis,  # type: ignore[arg-type]
    )
    registry = JobRegistry()
    registry.register(dub.definition(services))
    registry.register(dub.redub_definition(services))
    registry.register(dub.export_definition(services))
    return Project(
        dub_id,
        JobStore(db),
        registry,
        media,
        transcription,
        translator,
        synthesis,
        settings,
        db,
    )


def dubbed_project(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    source: Path,
    profile: str,
    reviewer: Reviewer | None = None,
) -> Project:
    """Dub ``source`` with ``profile``, through to a kept voice track."""
    with session_scope(db) as session:
        row = Dub(
            source_path=str(source),
            source_label=source.name,
            target_language="en",
            voice_profile_id=profile,
        )
        session.add(row)
        session.flush()
        dub_id = row.id

    project = attach(db, settings, service, dub_id, reviewer)
    submit(
        project.store,
        project.registry,
        source,
        target_language="en",
        voice_profile_id=profile,
        dub_id=dub_id,
    )
    (job,) = project.drain()
    assert job.state is JobState.SUCCEEDED, job.error

    # Forget the first run, so each test sees only what came after it.
    project.media.demuxed.clear()
    project.media.retimed.clear()
    project.media.muxed.clear()
    project.transcription.calls.clear()
    project.translator.calls.clear()
    project.synthesis.spoken.clear()
    project.synthesis.settings.clear()
    return project
