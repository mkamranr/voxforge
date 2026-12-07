"""A direction on one line re-dubs that line, with what it compiled to."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from redub_support import Project, dubbed_project
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.directing import compile_rules
from voxforge_core.jobs.kinds.dub.queueing import REDUB_KIND, enqueue_redub
from voxforge_core.jobs.state import JobState
from voxforge_core.synthesis import SynthesisService


@dataclass
class ToneReviewer:
    """An endpoint that records the tone it was asked to adapt in."""

    tones: list[str | None] = field(default_factory=list)

    def critique(self, source: str, literal: str, target: str) -> str:
        return "fine"

    def adapt(
        self,
        source: str,
        literal: str,
        critique: str,
        target: str,
        max_chars: int | None,
        tone: str | None = None,
    ) -> str:
        self.tones.append(tone)
        return f"{literal} ({tone})" if tone else literal


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"\0" * 2048)
    return path


def _redub(project: Project) -> dict[str, object]:
    enqueue_redub(project.store, project.dub_id)
    (redub,) = [job for job in project.drain() if job.kind == REDUB_KIND]
    assert redub.state is JobState.SUCCEEDED, redub.error
    assert redub.result is not None
    return dict(redub.result)


def _direct(project: Project, index: int, note: str) -> None:
    project.edit(index, direction=note, direction_json=compile_rules(note).to_json())


def test_a_note_respeaks_its_line_with_the_compiled_settings(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    source: Path,
    profile: str,
) -> None:
    project = dubbed_project(db, settings, service, source, profile)

    _direct(project, 0, "a bit slower")
    result = _redub(project)

    assert result["refitted"] == [0]
    assert len(project.synthesis.spoken) == 1
    assert project.synthesis.settings[0]["length_scale"] == pytest.approx(1.075)
    # "slower" forbids compression, so the line is never sped up to fit.
    (retimed,) = project.media.retimed
    assert retimed[2] == 1.0


def test_a_note_that_compiles_to_the_same_settings_rebuilds_nothing(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    source: Path,
    profile: str,
) -> None:
    project = dubbed_project(db, settings, service, source, profile)
    _direct(project, 0, "slower")
    _redub(project)
    project.synthesis.spoken.clear()

    _direct(project, 0, "Slower, please.")
    result = _redub(project)

    assert result["refitted"] == []
    assert project.synthesis.spoken == []


def test_with_an_endpoint_the_tone_reaches_the_adapted_translation(
    db: DbEngine,
    settings: Settings,
    service: SynthesisService,
    source: Path,
    profile: str,
) -> None:
    reviewer = ToneReviewer()
    project = dubbed_project(db, settings, service, source, profile, reviewer)
    reviewer.tones.clear()

    _direct(project, 1, "urgent")
    result = _redub(project)

    assert result["translated"] == [1]
    assert reviewer.tones == ["urgent"]
    assert project.segments()[1].adapted_text is not None
    assert project.segments()[1].adapted_text.endswith("(urgent)")
    assert result["refitted"] == [1]
