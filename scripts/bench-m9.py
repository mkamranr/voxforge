r"""Measured numbers for the M9 section of docs/benchmarks.md (ADR-026).

Two headlines: how long a book takes to render per hour of finished audio,
and how long one edited paragraph takes to reach a new ``.m4b``. Run by hand,
not in CI:

    uv run python scripts/bench-m9.py \
        --piper-python /path/to/venv-with-piper-tts/python \
        --ffmpeg-dir /path/to/ffmpeg/bin \
        --model-dir /path/holding/de_DE-thorsten-medium.onnx(.json)

What it runs is the product: the real ``narrate`` job on the worker loop, the
real Piper engine as a subprocess, and the pinned ffmpeg for the AAC encode.
The edit goes through ``save_script``, the function the API calls.

The book is synthetic: German sentences in paragraphs of two, in chapters,
sized by ``--paragraphs``. 600 paragraphs is about an hour of speech.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import shutil
import statistics
import tempfile
import time
from pathlib import Path

from sqlalchemy import Engine

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db.base import Base, create_database_engine, session_scope
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.db.models import VoiceProfile
from voxforge_core.engines.manifest import load_manifest
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import narrate
from voxforge_core.jobs.records import JobRecord
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.longform.importers import Imported
from voxforge_core.longform.script import parse
from voxforge_core.longform.store import create_book, get_book, save_script, set_cast
from voxforge_core.media.service import MediaService
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisService
from voxforge_worker.loop import WorkerLoop

REPO = Path(__file__).resolve().parents[1]
VOICE = "de_DE-thorsten-medium"
PER_CHAPTER = 60

SENTENCES = [
    "Heute beginnt der Bericht mit einer kurzen Einleitung.",
    "Die Stadt liegt am Ufer eines breiten Flusses.",
    "Am Morgen war der Markt voller Menschen.",
    "Niemand wusste genau, wann der Zug ankommen würde.",
    "Sie öffnete das Fenster und sah hinaus.",
    "Das Wetter änderte sich schneller als erwartet.",
    "Wir haben lange über diese Frage gesprochen.",
    "Er fand den Schlüssel unter dem alten Teppich.",
    "In der Ferne hörte man die Glocken läuten.",
    "Danach wurde es plötzlich sehr still.",
]


def _paragraph(index: int) -> str:
    first = SENTENCES[index % len(SENTENCES)]
    second = SENTENCES[(index * 7 + 3) % len(SENTENCES)]
    return f"{first} {second[:-1]}, zum {index}. Mal."


def _script(paragraphs: int) -> str:
    lines = ["---", "title: Ein langes Buch", "author: Bench Mark", "---", ""]
    for index in range(paragraphs):
        if index % PER_CHAPTER == 0:
            lines += [f"# Kapitel {index // PER_CHAPTER + 1}", ""]
        lines += [_paragraph(index), ""]
    return "\n".join(lines)


def _setup(
    args: argparse.Namespace,
) -> tuple[Settings, Engine, narrate.NarrateServices]:
    data = (
        Path(args.data_dir)
        if args.data_dir
        else Path(tempfile.mkdtemp(prefix="voxforge-bench-m9-"))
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
    services = narrate.NarrateServices(
        db=db, media=MediaService(Path(args.ffmpeg_dir)), synthesis=synthesis
    )
    return settings, db, services


def _book(settings: Settings, db: Engine, paragraphs: int) -> str:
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
        profile_id = profile.id
    book_id = create_book(
        db,
        settings.data_dir,
        Imported(parse(_script(paragraphs)), "script"),
        "bench.voxscript",
    )
    set_cast(db, book_id, {"narrator": profile_id})
    return book_id


def _render(store: JobStore, loop: WorkerLoop, book_id: str) -> tuple[float, JobRecord]:
    started = time.perf_counter()
    job_id = narrate.enqueue_narrate(store, book_id)
    loop.run_once()
    elapsed = time.perf_counter() - started
    job = store.get(job_id)
    if job is None or job.state is not JobState.SUCCEEDED:
        raise RuntimeError(f"render failed: {job.error if job else 'no job'}")
    return elapsed, job


def _stages(job: JobRecord) -> str:
    return ", ".join(
        f"{s.name} {(s.finished_at - s.started_at).total_seconds():.2f} s"
        for s in job.stages
        if s.started_at and s.finished_at
    )


def main() -> None:
    """Render the book, then edit one paragraph at a time and render again."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--piper-python", required=True)
    parser.add_argument("--ffmpeg-dir", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--paragraphs", type=int, default=600)
    parser.add_argument("--edits", type=int, default=5)
    parser.add_argument("--data-dir", help="where to work; a temp dir if not given")
    args = parser.parse_args()

    settings, db, services = _setup(args)
    registry = JobRegistry()
    registry.register(narrate.definition(services))
    store = JobStore(db)
    loop = WorkerLoop(store, registry, settings.data_dir)
    book_id = _book(settings, db, args.paragraphs)

    print(f"rendering {args.paragraphs} paragraphs...")
    elapsed, job = _render(store, loop, book_id)
    result = job.result or {}
    audio_s = float(result["duration_seconds"])
    export = Path(str(result["export_path"]))
    print(
        f"full render: {elapsed:.1f} s for {audio_s / 60:.1f} min of audio "
        f"({result['chapters']} chapters, {result['spoken']} pieces spoken)"
    )
    print(f"  per hour of audio: {elapsed / audio_s * 3600 / 60:.1f} min")
    print(f"  stages: {_stages(job)}")
    print(f"  .m4b: {export.stat().st_size / 2**20:.1f} MB")

    elapsed, job = _render(store, loop, book_id)
    result = job.result or {}
    print(
        f"unchanged re-render: {elapsed:.2f} s, spoke {result['spoken']}, "
        f"wrote {result['written']} chapter(s), reused export {result['reused']}"
    )

    times: list[float] = []
    step = max(1, args.paragraphs // (args.edits + 1))
    for run in range(args.edits):
        index = step * (run + 1)
        record = get_book(db, book_id)
        if record is None:
            raise LookupError(book_id)
        old = _paragraph(index)
        save_script(db, book_id, record.script.replace(old, old + " Ende.", 1))
        elapsed, job = _render(store, loop, book_id)
        result = job.result or {}
        times.append(elapsed)
        print(
            f"  edit {run + 1}: paragraph {index} -> new .m4b in {elapsed:.2f} s "
            f"(spoke {result['spoken']}, wrote {result['written']} chapter(s)); "
            f"{_stages(job)}"
        )
    print(
        f"one-paragraph edit to new .m4b: median {statistics.median(times):.2f} s, "
        f"min {min(times):.2f} s, max {max(times):.2f} s (n={len(times)})"
    )
    if services.synthesis is not None:
        services.synthesis.close()


if __name__ == "__main__":
    main()
