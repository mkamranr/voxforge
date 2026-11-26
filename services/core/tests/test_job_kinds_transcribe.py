"""The staged transcription job.

The settings and db fixtures come from conftest.py.

Backed by a stub service rather than a real ASR engine: what is under test is
the staging -- what gets addressed, what gets skipped, what the cleanup stage
does to a stored transcript -- and none of that needs a model to answer. The
engine itself has its own tests, and the M11 eval harness will measure accuracy.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.asr.transcription import TranscriptionRequest, TranscriptionResult
from voxforge_core.cleanup.settings import CleanupSettings, save_settings
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.db.models import Transcript
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import transcribe
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore
from voxforge_worker.loop import WorkerLoop

SPOKEN = "um so the API returns a um JSON payload"


@dataclass
class StubTranscription:
    """Enough of TranscriptionService for the job definition to run.

    Records every call, so a test can assert the expensive stage did *not*
    happen -- which is the whole claim resume makes and the one thing a
    passing job cannot demonstrate on its own.
    """

    db: DbEngine
    calls: list[TranscriptionRequest] = field(default_factory=list)
    text: str = SPOKEN
    speech: bool = True

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        self.calls.append(request)
        if not self.speech:
            return TranscriptionResult(
                transcript_id=None,
                text="",
                language="en",
                language_probability=0.0,
                duration_seconds=0.0,
                segments=[],
            )

        segments = [{"index": 0, "start": 0.0, "end": 2.0, "text": self.text}]
        with session_scope(self.db) as session:
            row = Transcript(
                source_path=str(request.audio_path),
                source_label=request.audio_path.name,
                engine_id="whisper",
                model_key=request.model_key,
                language="en",
                language_probability=0.98,
                duration_seconds=2.0,
                text=self.text,
                segments_json=json.dumps(segments),
            )
            session.add(row)
            session.flush()
            transcript_id = row.id

        return TranscriptionResult(
            transcript_id=transcript_id,
            text=self.text,
            language="en",
            language_probability=0.98,
            duration_seconds=2.0,
            segments=segments,
        )


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    path = tmp_path / "recording.wav"
    path.write_bytes(b"RIFF" + b"\0" * 1000)
    return path


@pytest.fixture
def service(db: DbEngine) -> StubTranscription:
    return StubTranscription(db=db)


@pytest.fixture
def registry(service: StubTranscription) -> JobRegistry:
    built = JobRegistry()
    built.register(transcribe.definition(service))  # type: ignore[arg-type]
    return built


@pytest.fixture
def store(db: DbEngine) -> JobStore:
    return JobStore(db)


def submit(store: JobStore, registry: JobRegistry, audio: Path, **extra: object) -> str:
    return store.create(
        transcribe.KIND,
        {"audio_path": str(audio), **extra},
        registry.specs(transcribe.KIND),
    )


def run(store: JobStore, registry: JobRegistry, settings: Settings) -> None:
    WorkerLoop(store, registry, settings.data_dir).run_once()


# -- the whole job ------------------------------------------------------------


def test_a_transcription_job_runs_all_three_stages(
    store: JobStore, registry: JobRegistry, settings: Settings, audio: Path
) -> None:
    job_id = submit(store, registry, audio)
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED, job.error
    assert [stage.name for stage in job.stages] == ["probe", "transcribe", "cleanup"]
    assert job.result is not None
    assert job.result["transcript_id"]


def test_missing_audio_fails_in_probe_before_the_engine_runs(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    service: StubTranscription,
    tmp_path: Path,
) -> None:
    """The cheap stage catches it, so no model is loaded to find out."""
    job_id = submit(store, registry, tmp_path / "gone.wav")
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert "stage 0 (probe)" in (job.error or "")
    assert service.calls == []


def test_silence_is_a_result_not_a_failure(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    service: StubTranscription,
    audio: Path,
) -> None:
    """A recording with no speech has been transcribed correctly."""
    service.speech = False
    job_id = submit(store, registry, audio)
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.SUCCEEDED
    assert job.result is not None
    assert job.result["transcript_id"] is None


# -- cleanup ------------------------------------------------------------------


def test_cleanup_stores_the_cleaned_text_beside_the_original(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    db: DbEngine,
    audio: Path,
) -> None:
    """ADR-014: cleanup can never lose what the engine actually heard."""
    save_settings(settings.data_dir, CleanupSettings(remove_fillers=True))
    job_id = submit(store, registry, audio)
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None and job.result is not None
    with session_scope(db) as session:
        stored = session.get(Transcript, str(job.result["transcript_id"]))
        assert stored is not None
        assert stored.text == SPOKEN, "the original must survive verbatim"
        assert stored.cleaned_text is not None
        assert "um " not in stored.cleaned_text
        assert stored.cleanup_applied == "rules"


def test_cleanup_records_nothing_when_it_changes_nothing(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    service: StubTranscription,
    db: DbEngine,
    audio: Path,
) -> None:
    """A cleaned_text identical to the original is noise in the table."""
    service.text = "The API returns a JSON payload."
    save_settings(settings.data_dir, CleanupSettings(remove_fillers=True))
    job_id = submit(store, registry, audio)
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None and job.result is not None
    with session_scope(db) as session:
        stored = session.get(Transcript, str(job.result["transcript_id"]))
        assert stored is not None
        assert stored.cleaned_text is None
        assert stored.cleanup_applied is None


def test_cleanup_never_contacts_an_endpoint(
    store: JobStore, registry: JobRegistry, settings: Settings, audio: Path
) -> None:
    """ADR-014: sending text off the machine is a separate, deliberate act.

    Enabled in settings and still not used by the job. A background job that
    quietly posted a transcript to a remote model would be the exact behaviour
    that ADR forbids.
    """
    save_settings(
        settings.data_dir,
        CleanupSettings(
            enabled=True,
            base_url="http://192.0.2.1:11434",
            model="llama3",
            remove_fillers=True,
        ),
    )
    job_id = submit(store, registry, audio)
    run(store, registry, settings)

    job = store.get(job_id)
    assert job is not None
    # If the endpoint had been called this would hang or fail; TEST-NET-1 is
    # unroutable by definition (RFC 5737).
    assert job.state is JobState.SUCCEEDED, job.error
    assert job.result is not None
    assert job.result["cleanup_applied"] == "rules"


# -- resume -------------------------------------------------------------------


def test_the_expensive_stage_is_skipped_when_its_address_matches(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    service: StubTranscription,
    audio: Path,
) -> None:
    """The claim resume actually makes: an hour of audio is not re-run."""
    job_id = submit(store, registry, audio)
    run(store, registry, settings)
    assert len(service.calls) == 1

    stage_hash = store.get(job_id).stages[1].checkpoint_hash  # type: ignore[union-attr]
    reopened = store.stages.begin(job_id, 1, checkpoint_hash=stage_hash)

    assert reopened.state is StageState.SUCCEEDED
    assert len(service.calls) == 1, "the engine must not have run again"


def test_a_different_model_is_a_different_address(
    store: JobStore, registry: JobRegistry, settings: Settings, audio: Path
) -> None:
    """Otherwise a resume would reuse a transcript from the wrong model."""
    first = submit(store, registry, audio, model_key="tiny.en")
    run(store, registry, settings)
    second = submit(store, registry, audio, model_key="base")
    run(store, registry, settings)

    one, two = store.get(first), store.get(second)
    assert one is not None and two is not None
    assert one.stages[1].checkpoint_hash != two.stages[1].checkpoint_hash


def test_an_edited_file_is_a_different_address(
    store: JobStore, registry: JobRegistry, settings: Settings, audio: Path
) -> None:
    """Size and mtime, not a content hash -- see the probe stage's docstring."""
    first = submit(store, registry, audio)
    run(store, registry, settings)

    audio.write_bytes(b"RIFF" + b"\0" * 2000)

    second = submit(store, registry, audio)
    run(store, registry, settings)

    one, two = store.get(first), store.get(second)
    assert one is not None and two is not None
    assert one.stages[1].checkpoint_hash != two.stages[1].checkpoint_hash
