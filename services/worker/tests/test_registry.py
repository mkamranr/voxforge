"""Which job kinds a worker registers, given the engines it has.

A kind whose engine is missing is not registered, so "no ASR installed" reads
as a setup problem rather than as a job that fails with an engine traceback.
Dubbing depends on transcription, so it follows the same rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.kinds import dub, narrate, synthesize, transcribe
from voxforge_worker.registry import build_registry


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings on a throwaway data directory, never the real one."""
    resolved = Settings(_env_file=None, data_dir=tmp_path / "data")
    resolved.ensure_data_dirs()
    return resolved


@pytest.fixture
def db(settings: Settings) -> DbEngine:
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return engine


@dataclass
class FakeServices:
    """Enough of EngineServices to decide what gets registered."""

    settings: Settings
    db: DbEngine
    synthesis: object | None = None
    transcription: object | None = None
    translation: object | None = None
    separation: object | None = None
    diarization: object | None = None
    models: object | None = None
    registry: object | None = None
    repo_root: Path = Path()


def _services(settings: Settings, db: DbEngine, *, tts: bool, asr: bool) -> Any:
    return cast(
        Any,
        FakeServices(
            settings=settings,
            db=db,
            synthesis=object() if tts else None,
            transcription=object() if asr else None,
        ),
    )


def test_a_full_machine_registers_every_kind(settings: Settings, db: DbEngine) -> None:
    registry = build_registry(_services(settings, db, tts=True, asr=True))
    assert set(registry.definitions) == {
        synthesize.KIND,
        transcribe.KIND,
        dub.KIND,
        dub.REDUB_KIND,
        dub.EXPORT_KIND,
        narrate.KIND,
    }


def test_no_asr_means_no_transcription_and_no_dubbing(
    settings: Settings, db: DbEngine
) -> None:
    """Keep dubbing tied to the ASR engine.

    Dubbing transcribes, so registering it without one would turn a missing
    install into a job that fails four stages in.
    """
    registry = build_registry(_services(settings, db, tts=True, asr=False))
    assert transcribe.KIND not in registry.definitions
    assert dub.KIND not in registry.definitions
    # Re-dubs and exports never transcribe, so they stay (ADR-023).
    assert dub.REDUB_KIND in registry.definitions
    assert dub.EXPORT_KIND in registry.definitions


def test_no_tts_still_allows_transcription(settings: Settings, db: DbEngine) -> None:
    registry = build_registry(_services(settings, db, tts=False, asr=True))
    assert synthesize.KIND not in registry.definitions
    assert transcribe.KIND in registry.definitions
    # Its plan stage reports the missing engine with the fix (ADR-026).
    assert narrate.KIND in registry.definitions


def test_dubbing_needs_no_tts_engine_yet(settings: Settings, db: DbEngine) -> None:
    """Register dubbing without a TTS engine.

    Stages 1-5 do not synthesize. When stage 7 lands this becomes false, and
    this test is where that change gets noticed.
    """
    registry = build_registry(_services(settings, db, tts=False, asr=True))
    assert dub.KIND in registry.definitions
