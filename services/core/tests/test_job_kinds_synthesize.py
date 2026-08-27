"""The staged synthesis job, against the stub engine.

The point of these is the middle stage. Everything else in M4 could be proved
with a fake definition; per-sentence resume can only be proved by rendering
sentences, interrupting, and rendering again.

The settings / db / service / profile fixtures come from conftest.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.audio import detect, read_wav
from voxforge_core.config import Settings
from voxforge_core.db import session_scope
from voxforge_core.jobs.definitions import JobCancelled, JobContext, JobRegistry
from voxforge_core.jobs.kinds import synthesize
from voxforge_core.jobs.runner import run_job
from voxforge_core.jobs.state import JobState, StageState
from voxforge_core.jobs.store import JobStore
from voxforge_core.synthesis import SynthesisService
from voxforge_worker.loop import WorkerLoop

TEXT = "First sentence. Second sentence. Third sentence."


@pytest.fixture
def store(db: DbEngine) -> JobStore:
    return JobStore(db)


@pytest.fixture
def registry(service: SynthesisService) -> JobRegistry:
    built = JobRegistry()
    built.register(synthesize.definition(service))
    return built


def submit(
    store: JobStore, registry: JobRegistry, profile: str, text: str = TEXT
) -> str:
    return store.create(
        synthesize.KIND,
        {"profile_id": profile, "text": text},
        registry.specs(synthesize.KIND),
    )


# -- the whole job ------------------------------------------------------------


def test_a_synthesis_job_produces_a_watermarked_take(
    store: JobStore, registry: JobRegistry, settings: Settings, profile: str
) -> None:
    job_id = submit(store, registry, profile)

    WorkerLoop(store, registry, settings.data_dir).run_once()

    job = store.get(job_id)
    assert job is not None, "job vanished"
    assert job.state is JobState.SUCCEEDED, job.error
    assert job.result is not None
    audio = Path(str(job.result["audio_path"]))
    assert audio.is_file()
    assert job.result["watermark_scheme"] == "voxforge-ss-v1"
    assert detect(read_wav(audio)).detected


def test_the_render_stage_reports_one_item_per_sentence(
    store: JobStore, registry: JobRegistry, settings: Settings, profile: str
) -> None:
    job_id = submit(store, registry, profile)
    WorkerLoop(store, registry, settings.data_dir).run_once()

    job = store.get(job_id)
    assert job is not None
    render = job.stages[1]
    assert render.name == "render"
    assert render.items_total == 3
    assert render.items_done == 3


def test_the_take_is_the_sentences_joined(
    store: JobStore, registry: JobRegistry, settings: Settings, profile: str
) -> None:
    """Not the first sentence, and not one sentence repeated three times."""
    single = submit(store, registry, profile, text="First sentence.")
    WorkerLoop(store, registry, settings.data_dir).run_once()
    one = store.get(single)
    assert one is not None and one.result is not None

    three = submit(store, registry, profile, text=TEXT)
    WorkerLoop(store, registry, settings.data_dir).run_once()
    many = store.get(three)
    assert many is not None and many.result is not None

    assert float(str(many.result["duration_seconds"])) > float(
        str(one.result["duration_seconds"])
    )


def test_scratch_pieces_are_cleaned_up(
    store: JobStore, registry: JobRegistry, settings: Settings, profile: str
) -> None:
    """Left behind, they would be a second copy of every narration ever made."""
    submit(store, registry, profile)
    WorkerLoop(store, registry, settings.data_dir).run_once()

    scratch = settings.data_dir / "jobs" / "synthesize"
    leftovers = list(scratch.rglob("*.wav")) if scratch.exists() else []
    assert leftovers == []


# -- resume -------------------------------------------------------------------


def test_an_interrupted_render_resumes_at_the_sentence_it_reached(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    profile: str,
    service: SynthesisService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gap G3, at the granularity that matters for a long narration.

    The first attempt dies on the third sentence. The second must render only
    the third -- not all three -- because the first two are already on disk.
    """
    job_id = submit(store, registry, profile)

    rendered: list[str] = []
    real_render = service.render_one
    fail_on_third = True

    # A spy that both records and delegates. An earlier version swapped the
    # spy out for the real function on the retry, so the retry recorded
    # nothing and the assertion "only the third was re-rendered" passed
    # vacuously -- it would have passed just as well if all three had run.
    def spy(plan: object, text: str) -> object:
        rendered.append(text)
        if fail_on_third and len(rendered) == 3:
            raise RuntimeError("engine died")
        return real_render(plan, text)  # type: ignore[arg-type]

    monkeypatch.setattr(service, "render_one", spy)
    WorkerLoop(store, registry, settings.data_dir).run_once()

    failed = store.get(job_id)
    assert failed is not None
    assert failed.state is JobState.FAILED
    assert failed.stages[1].items_done == 2, "two sentences got written"
    assert rendered == ["First sentence.", "Second sentence.", "Third sentence."]

    # A fresh attempt with a working engine, same spy so calls are still seen.
    fail_on_third = False
    rendered.clear()
    store.stages.begin(job_id, 1)
    store.stages.fail(job_id, 1, "reset for the retry")
    with session_scope(store.engine) as session:
        from voxforge_core.db.jobs import Job

        row = session.get(Job, job_id)
        assert row is not None
        row.state = JobState.QUEUED.value
        row.finished_at = None
        row.error = None

    WorkerLoop(store, registry, settings.data_dir).run_once()

    done = store.get(job_id)
    assert done is not None
    assert done.state is JobState.SUCCEEDED, done.error
    assert rendered == ["Third sentence."], (
        f"expected only the missing sentence to be re-rendered, got {rendered}"
    )


def test_the_plan_stage_is_skipped_on_resume(
    store: JobStore, registry: JobRegistry, settings: Settings, profile: str
) -> None:
    """Its checkpoint matches, so it is not re-run."""
    job_id = submit(store, registry, profile)
    WorkerLoop(store, registry, settings.data_dir).run_once()

    first = store.get(job_id)
    assert first is not None
    plan_hash = first.stages[0].checkpoint_hash
    assert plan_hash

    reopened = store.stages.begin(job_id, 0, checkpoint_hash=plan_hash)
    assert reopened.state is StageState.SUCCEEDED


# -- failure and cancellation --------------------------------------------------


def test_an_unknown_profile_fails_in_the_plan_stage(
    store: JobStore, registry: JobRegistry, settings: Settings
) -> None:
    """Before an engine is started, not after a model load."""
    job_id = store.create(
        synthesize.KIND,
        {"profile_id": "nope", "text": TEXT},
        registry.specs(synthesize.KIND),
    )
    WorkerLoop(store, registry, settings.data_dir).run_once()

    job = store.get(job_id)
    assert job is not None
    assert job.state is JobState.FAILED
    assert "stage 0 (plan)" in (job.error or "")
    assert job.stages[1].state is StageState.PENDING


def test_cancelling_stops_between_sentences(
    store: JobStore,
    registry: JobRegistry,
    settings: Settings,
    profile: str,
    service: SynthesisService,
) -> None:
    job_id = submit(store, registry, profile)
    store.claim_next(worker_pid=1)

    context = JobContext(
        job_id=job_id,
        kind=synthesize.KIND,
        request={"profile_id": profile, "text": TEXT},
        store=store,
        data_dir=settings.data_dir,
        is_cancelled=lambda: True,
    )
    definition = registry.get(synthesize.KIND)

    with pytest.raises(JobCancelled):
        run_job(context, definition)

    # Nothing was rendered, because the check comes first.
    scratch = settings.data_dir / "jobs" / "synthesize"
    assert not scratch.exists() or list(scratch.rglob("*.wav")) == []
