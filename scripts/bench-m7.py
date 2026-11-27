r"""Measured numbers for the M7 section of docs/benchmarks.md (ADR-023).

The headline: a one-word edit in a two-hour dub, from saving it to the
patched voice track being playable. Run by hand, not in CI:

    uv run python scripts/bench-m7.py \
        --piper-python /path/to/venv-with-piper-tts/python \
        --ffmpeg-dir /path/to/ffmpeg/bin \
        --model-dir /path/holding/de_DE-thorsten-medium.onnx(.json)

What it runs is the product, not a model of it: the real ``redub`` and
``export`` jobs, a real worker loop on a thread (so the idle poll is in the
number), the real Piper engine as a subprocess, and the pinned ffmpeg. Edits
go through ``edit_line`` and ``requeue``, the functions the API calls.

The project is synthetic: 1,309 distinct German lines, one every 5.5 s, over
two hours. Building it is a full re-dub, and that time is reported too.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import random
import shutil
import statistics
import tempfile
import threading
import time
import wave
from pathlib import Path

from sqlalchemy import Engine, select

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.dubs import Dub, DubSegment
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.engines.manifest import load_manifest
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.kinds.dub.lines import project_dir
from voxforge_core.jobs.kinds.dub.queueing import (
    EXPORT_KIND,
    REDUB_KIND,
    enqueue_redub,
)
from voxforge_core.jobs.kinds.dub.review import edit_line, requeue
from voxforge_core.jobs.records import JobRecord
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.ffmpeg import DUB_SAMPLE_RATE_HZ
from voxforge_core.media.service import MediaService
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisService
from voxforge_worker.loop import WorkerLoop

REPO = Path(__file__).resolve().parents[1]
#: One line every 5.5 s, said in the first 4.4 s of it. These sentences take
#: 2.7 to 4.9 s to say, so a finished project has no line running late. At
#: 4 s spacing 43% of lines were late after the build: a project no one would
#: ship, in which any edit inside a late run moves every line after it.
SPACING_S = 5.5
WINDOW_S = 4.4
DURATION_S = 2 * 3600.0
LINES = round(DURATION_S / SPACING_S)
VOICE = "de_DE-thorsten-medium"

SENTENCES = [
    "Heute beginnt der Bericht mit einer kurzen Einleitung",
    "Die Stadt liegt am Ufer eines breiten Flusses",
    "Am Morgen war der Markt voller Menschen",
    "Niemand wusste genau, wann der Zug ankommen würde",
    "Sie öffnete das Fenster und sah hinaus",
    "Das Wetter änderte sich schneller als erwartet",
    "Wir haben lange über diese Frage gesprochen",
    "Er fand den Schlüssel unter dem alten Teppich",
    "In der Ferne hörte man die Glocken läuten",
    "Danach wurde es plötzlich sehr still",
]


def _text(index: int, word: str = "Teil") -> str:
    return f"{SENTENCES[index % len(SENTENCES)]}, {word} {index}."


def _setup(args: argparse.Namespace) -> tuple[Settings, Engine, dub.DubServices]:
    data = (
        Path(args.data_dir)
        if args.data_dir
        else Path(tempfile.mkdtemp(prefix="voxforge-bench-m7-"))
    )
    data.mkdir(parents=True, exist_ok=True)
    settings = Settings(_env_file=None, data_dir=data)
    settings.ensure_data_dirs()
    db = create_database_engine(settings.database_path)
    Base.metadata.create_all(db)
    JobsBase.metadata.create_all(db)

    spec = find_model("piper", VOICE)
    if spec is None:
        raise SystemExit(f"{VOICE} is not in the catalog")
    models = ModelManager(settings.models_dir, db)
    target = models.install_dir("piper", VOICE)
    target.mkdir(parents=True, exist_ok=True)
    for file in spec.files:
        shutil.copy2(Path(args.model_dir) / file.filename, target / file.filename)

    # The engine runs from its source with the given interpreter, which has
    # piper-tts installed: the same code the engine image runs.
    os.environ["PYTHONPATH"] = str(REPO / "services/engines/piper/src")
    manifest = dataclasses.replace(
        load_manifest(REPO / "services/engines/piper/manifest.yaml"),
        interpreter=str(Path(args.piper_python).resolve()),
    )
    synthesis = SynthesisService(
        settings=settings, db=db, models=models, manifest=manifest, repo_root=REPO
    )
    services = dub.DubServices(
        media=MediaService(Path(args.ffmpeg_dir)),
        transcription=None,
        db=db,
        translator=None,
        synthesis=synthesis,
    )
    return settings, db, services


def _project(settings: Settings, db: Engine) -> str:
    """The benchmark's dub: the one already in the data directory, or a new one.

    Reusing one keeps its rendered pieces, which are found by address, so an
    interrupted build resumes rather than starting again.
    """
    with session_scope(db) as session:
        existing = session.scalar(select(Dub.id))
        if existing is not None:
            return existing
    source = settings.data_dir / "source.wav"
    with wave.open(str(source), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44_100)
        handle.writeframes(b"\0\0" * 44_100)
    with session_scope(db) as session:
        profile = VoiceProfile(
            name="Thorsten",
            engine_id="piper",
            engine_voice_id=VOICE,
            consent_class=ConsentClass.LICENSED,
            consent_reference="Thorsten-Voice dataset, CC0",
        )
        session.add(profile)
        session.flush()
        project = Dub(
            source_path=str(source),
            source_label="two-hours.m4a",
            source_language="en",
            target_language="de",
            duration_seconds=DURATION_S,
            voice_profile_id=profile.id,
            has_video=False,
        )
        session.add(project)
        session.flush()
        for index in range(LINES):
            start = index * SPACING_S
            session.add(
                DubSegment(
                    dub_id=project.id,
                    index=index,
                    start_seconds=start,
                    end_seconds=start + WINDOW_S,
                    source_text=f"Source line {index}.",
                    literal_text=_text(index),
                    content_address=f"{index:064d}",
                )
            )
        return project.id


def _seed_pieces(data_dir: Path, dub_id: str, pieces: Path | None) -> int:
    """Copy rendered speech from an earlier run into this project's folder.

    A piece is named by the address of its text, voice, model and settings,
    so one from another run is the same audio. This only skips rendering it
    again; it does not change what is timed, which starts after the build.
    """
    if pieces is None:
        return 0
    target = project_dir(data_dir, dub_id) / "speech"
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for piece in pieces.glob("*.wav"):
        if not (target / piece.name).exists():
            shutil.copyfile(piece, target / piece.name)
            copied += 1
    return copied


def _late(db: Engine, dub_id: str) -> int:
    """Lines placed more than a hop after where they were said."""
    with session_scope(db) as session:
        rows = session.scalars(select(DubSegment).where(DubSegment.dub_id == dub_id))
        hop = 512
        return sum(
            1
            for row in rows
            if row.placed_frame is not None
            and row.placed_frame
            - round(row.start_seconds * DUB_SAMPLE_RATE_HZ / hop) * hop
            > hop
        )


def _version(db: Engine, dub_id: str) -> int:
    with session_scope(db) as session:
        row = session.get(Dub, dub_id)
        if row is None:
            raise LookupError(dub_id)
        return row.track_version


def _wait(db: Engine, dub_id: str, beyond: int, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    while _version(db, dub_id) <= beyond:
        if time.monotonic() > deadline:
            raise TimeoutError("the re-dub did not finish")
        time.sleep(0.005)


def _finished(store: JobStore, job_id: str, timeout_s: float = 60) -> JobRecord:
    """The job once it has stored its result.

    The track version moves inside the patch stage, which is the moment an
    edit is playable and what is timed. The job's result lands just after.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        job = store.get(job_id)
        if job is not None and job.state in {JobState.SUCCEEDED, JobState.FAILED}:
            if job.state is JobState.FAILED:
                raise RuntimeError(f"job {job_id} failed: {job.error}")
            return job
        if time.monotonic() > deadline:
            raise TimeoutError(f"job {job_id} did not finish")
        time.sleep(0.01)


def _stage_times(store: JobStore, job_id: str) -> dict[str, float]:
    job = _finished(store, job_id)
    return {
        s.name: (s.finished_at - s.started_at).total_seconds()
        for s in job.stages
        if s.started_at and s.finished_at
    }


def _summary(label: str, values: list[float]) -> str:
    ordered = sorted(values)
    p95 = ordered[max(0, round(0.95 * len(ordered)) - 1)]
    return (
        f"{label}: median {statistics.median(ordered):.2f} s, p95 {p95:.2f} s, "
        f"min {ordered[0]:.2f} s, max {ordered[-1]:.2f} s (n={len(ordered)})"
    )


def main() -> None:
    """Build the project, time the edits, then wait for the export."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--piper-python", required=True)
    parser.add_argument("--ffmpeg-dir", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument(
        "--pieces-from",
        help="a speech/ folder from an earlier run, to skip re-rendering it",
    )
    parser.add_argument(
        "--data-dir",
        help="reuse this directory: a build interrupted there resumes",
    )
    args = parser.parse_args()

    settings, db, services = _setup(args)
    registry = JobRegistry()
    registry.register(dub.redub_definition(services))
    registry.register(dub.export_definition(services))
    store = JobStore(db)
    dub_id = _project(settings, db)
    pieces = Path(args.pieces_from) if args.pieces_from else None
    seeded = _seed_pieces(settings.data_dir, dub_id, pieces)
    if seeded:
        print(f"seeded {seeded} rendered piece(s) from {pieces}")

    stop = threading.Event()
    worker = threading.Thread(
        target=WorkerLoop(
            store, registry, settings.data_dir, should_stop=stop.is_set
        ).run_forever,
        daemon=True,
    )
    worker.start()

    print(f"building a {DURATION_S / 3600:.1f} h project of {LINES} lines...")
    started = time.perf_counter()
    # No track yet, so requeue would wait for a first dub: queue it directly.
    first = enqueue_redub(store, dub_id)
    _wait(db, dub_id, 0, timeout_s=3600)
    build_s = time.perf_counter() - started
    print(f"full build (synthesize, fit, lay out {LINES} lines): {build_s:.1f} s")
    print(f"  stages: {_stage_times(store, first)}")
    print(f"  lines running late after the build: {_late(db, dub_id)} of {LINES}")

    rng = random.Random(7)  # noqa: S311 - choosing lines, not secrets
    indices = rng.sample(range(10, LINES - 10), args.runs)
    playable: list[float] = []
    stages: dict[str, list[float]] = {}
    rewritten: list[int] = []
    for run, index in enumerate(indices):
        before = _version(db, dub_id)
        started = time.perf_counter()
        edit_line(db, dub_id, index, adapted_text=_text(index, word="Abschnitt"))
        job_id = requeue(db, store, dub_id)
        if job_id is None:
            raise RuntimeError("the edit queued no re-dub")
        _wait(db, dub_id, before, timeout_s=120)
        elapsed = time.perf_counter() - started
        playable.append(elapsed)
        job = _finished(store, job_id)
        if job.result is None:
            raise RuntimeError(f"re-dub {job_id} stored no result")
        rewritten.append(len(job.result["rewritten"]))
        for name, seconds in _stage_times(store, job_id).items():
            stages.setdefault(name, []).append(seconds)
        print(f"  run {run + 1:2d}: line {index:4d} playable in {elapsed:.2f} s")
        # Long enough for the export to start, so the next edit has to make
        # it give way, as it would in use.
        time.sleep(1.0)

    print(_summary("edit to playable", playable))
    for name, values in stages.items():
        print(f"  {name}: median {statistics.median(values) * 1000:.0f} ms")
    print(f"  lines rewritten per edit: {sorted(set(rewritten))}")

    print("waiting for the last export to finish...")
    deadline = time.monotonic() + 3600
    while True:
        jobs = [j for j in store.list_jobs(limit=200) if j.kind == EXPORT_KIND]
        latest = jobs[0]
        if latest.state in {JobState.SUCCEEDED, JobState.FAILED}:
            break
        if time.monotonic() > deadline:
            raise TimeoutError("the export did not finish")
        time.sleep(1.0)
    superseded = sum(1 for j in jobs if j.result and j.result.get("superseded") is True)
    print(
        f"export of the {DURATION_S / 3600:.1f} h track: "
        f"{_stage_times(store, latest.id).get('mux', float('nan')):.1f} s "
        f"({latest.state.value}); {superseded} earlier export(s) gave way"
    )
    redubs = [j for j in store.list_jobs(limit=200) if j.kind == REDUB_KIND]
    print(
        f"re-dub jobs: {len(redubs)}, all succeeded: "
        f"{all(j.state is JobState.SUCCEEDED for j in redubs)}"
    )
    stop.set()
    worker.join(timeout=10)


if __name__ == "__main__":
    main()
