r"""Measured numbers for the M10 section of docs/benchmarks.md.

Two parts, both on the real product:

1. ``.voxproj`` for the two-hour project ``bench-m7.py`` builds: export time
   and size, full and lean; import time into a fresh data directory; and a
   re-dub there, counting the lines the engine is asked to speak (ADR-030
   says none).
2. The OpenAI-compatible route against the native one, through uvicorn on
   loopback with the real Piper engine: request time for the same kind of
   sentence on each, and the first chunk of a streamed response (spec §9:
   at most 400 ms).

Run by hand, not in CI:

    uv run python scripts/bench-m10.py \
        --piper-python /path/to/venv-with-piper-tts/python \
        --ffmpeg-dir /path/to/ffmpeg/bin \
        --model-dir /path/holding/de_DE-thorsten-medium.onnx(.json) \
        [--pieces-from /earlier/run/dubs/<id>/speech]

``--pieces-from`` reuses speech rendered by an earlier run, found by address,
so the build only fits and lays out the lines.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import shutil
import socket
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx2 as httpx
import uvicorn
from sqlalchemy import Engine

from voxforge_core.archives import Limits
from voxforge_core.config import Settings
from voxforge_core.db.base import Base, create_database_engine
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.jobs.definitions import JobRegistry
from voxforge_core.jobs.kinds import dub
from voxforge_core.jobs.kinds.dub.queueing import enqueue_redub
from voxforge_core.jobs.state import JobState
from voxforge_core.jobs.store import JobStore
from voxforge_core.media.service import MediaService
from voxforge_core.models.catalog import find_model
from voxforge_core.models.manager import ModelManager
from voxforge_core.projects import export_project, import_project
from voxforge_core.synthesis import SynthesisService
from voxforge_worker.loop import WorkerLoop

REPO = Path(__file__).resolve().parents[1]
LIMITS = Limits(members=20_000, member_bytes=2 * 1024**3, total_bytes=8 * 1024**3)
SENTENCES = 20


def _bench_m7() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "bench_m7", REPO / "scripts/bench-m7.py"
    )
    if spec is None or spec.loader is None:
        raise SystemExit("scripts/bench-m7.py is missing")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _summary(label: str, values: list[float]) -> str:
    ordered = sorted(values)
    p95 = ordered[max(0, round(0.95 * len(ordered)) - 1)]
    return (
        f"{label}: median {statistics.median(values) * 1000:.0f} ms, "
        f"p95 {p95 * 1000:.0f} ms, n = {len(values)}"
    )


def _mb(path: Path) -> str:
    return f"{path.stat().st_size / 1024**2:.1f} MB"


# -- part 1: .voxproj --------------------------------------------------------


def _build(m7: ModuleType, args: argparse.Namespace) -> tuple[Settings, Engine, str]:
    settings, db, services = m7._setup(args)
    dub_id = m7._project(settings, db)
    pieces = Path(args.pieces_from) if args.pieces_from else None
    seeded = m7._seed_pieces(settings.data_dir, dub_id, pieces)
    if seeded:
        print(f"seeded {seeded} rendered piece(s)")
    registry = JobRegistry()
    registry.register(dub.redub_definition(services))
    store = JobStore(db)
    stop = threading.Event()
    worker = threading.Thread(
        target=WorkerLoop(
            store, registry, settings.data_dir, should_stop=stop.is_set
        ).run_forever,
        daemon=True,
    )
    worker.start()
    started = time.perf_counter()
    enqueue_redub(store, dub_id)
    m7._wait(db, dub_id, 0, timeout_s=7200)
    print(f"built the {m7.LINES}-line project in {time.perf_counter() - started:.0f} s")
    stop.set()
    worker.join(timeout=10)
    services.synthesis.close()
    return settings, db, dub_id


@dataclasses.dataclass
class _Counting:
    inner: SynthesisService
    spoken: int = 0

    def prepare(self, request: Any) -> Any:
        return self.inner.prepare(request)

    def render_one(self, plan: Any, text: str) -> Any:
        self.spoken += 1
        return self.inner.render_one(plan, text)


def _fresh(root: Path, args: argparse.Namespace, voice: str) -> tuple[Settings, Engine]:
    settings = Settings(_env_file=None, data_dir=root)
    settings.ensure_data_dirs()
    db = create_database_engine(settings.database_path)
    Base.metadata.create_all(db)
    JobsBase.metadata.create_all(db)
    spec = find_model("piper", voice)
    if spec is None:
        raise SystemExit(f"{voice} is not in the catalog")
    target = ModelManager(settings.models_dir, db).install_dir("piper", voice)
    target.mkdir(parents=True, exist_ok=True)
    for file in spec.files:
        shutil.copy2(Path(args.model_dir) / file.filename, target / file.filename)
    return settings, db


def _re_render(
    settings: Settings, db: Engine, dub_id: str, args: argparse.Namespace, manifest: Any
) -> tuple[int, float]:
    """Re-dub the imported project; return lines spoken and seconds taken."""
    synthesis = _Counting(
        SynthesisService(
            settings=settings,
            db=db,
            models=ModelManager(settings.models_dir, db),
            manifest=manifest,
            repo_root=REPO,
        )
    )
    services = dub.DubServices(
        media=MediaService(Path(args.ffmpeg_dir)),
        transcription=None,
        db=db,
        translator=None,
        synthesis=synthesis,  # type: ignore[arg-type]
    )
    registry = JobRegistry()
    registry.register(dub.redub_definition(services))
    store = JobStore(db)
    job_id = enqueue_redub(store, dub_id)
    loop = WorkerLoop(store, registry, settings.data_dir)
    started = time.perf_counter()
    while (job := store.get(job_id)) is not None and job.state is JobState.QUEUED:
        loop.run_once()
    elapsed = time.perf_counter() - started
    job = store.get(job_id)
    if job is None or job.state is not JobState.SUCCEEDED:
        raise RuntimeError(f"the re-dub did not succeed: {job and job.error}")
    synthesis.inner.close()
    return synthesis.spoken, elapsed


def part_one(m7: ModuleType, args: argparse.Namespace) -> tuple[Settings, Any]:
    """Build the project, export it both ways, import each, re-dub the full one."""
    settings, db, dub_id = _build(m7, args)
    out = Path(tempfile.mkdtemp(prefix="voxforge-bench-m10-files-"))
    files: dict[str, Path] = {}
    for lean in (False, True):
        name = "lean" if lean else "full"
        target = out / f"two-hours-{name}.voxproj"
        started = time.perf_counter()
        result = export_project(db, settings.data_dir, "dub", dub_id, target, lean=lean)
        elapsed = time.perf_counter() - started
        print(
            f"export {name}: {elapsed:.1f} s, {_mb(target)}, "
            f"{result.audio_files} audio file(s)"
        )
        files[name] = target

    manifest = dataclasses.replace(
        m7.load_manifest(REPO / "services/engines/piper/manifest.yaml"),
        interpreter=str(Path(args.piper_python).resolve()),
    )
    for name, file in files.items():
        root = Path(tempfile.mkdtemp(prefix=f"voxforge-bench-m10-{name}-"))
        other, other_db = _fresh(root, args, m7.VOICE)
        started = time.perf_counter()
        opened = import_project(other_db, other.data_dir, file, LIMITS)
        print(
            f"import {name}: {time.perf_counter() - started:.1f} s "
            f"({opened.voices_created} voice(s) created)"
        )
        if name == "full":
            spoken, seconds = _re_render(
                other, other_db, opened.project_id, args, manifest
            )
            print(
                f"re-dub after a full import: {spoken} line(s) spoken, {seconds:.1f} s"
            )
    return settings, manifest


# -- part 2: the OpenAI-compatible route --------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def part_two(settings: Settings, manifest: Any, voice_name: str) -> None:
    """Time the native and OpenAI-compatible routes against the same engine."""
    from voxforge_api.app import create_app

    served = settings.model_copy(update={"port": _free_port(), "manage_worker": False})
    app = create_app(settings=served)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=served.port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    resources = app.state.resources
    resources.synthesis = SynthesisService(
        settings=resources.settings,
        db=resources.db,
        models=resources.models,
        manifest=manifest,
        repo_root=REPO,
    )
    base = f"http://127.0.0.1:{served.port}"
    try:
        with httpx.Client(base_url=base, timeout=120) as client:
            profile = next(
                v for v in client.get("/v1/voices").json() if v["name"] == voice_name
            )
            # Warm the engine, so neither route pays for its start.
            client.post(
                "/v1/synthesize", json={"profile_id": profile["id"], "text": "Hallo."}
            )

            native: list[float] = []
            openai: list[float] = []
            first_chunk: list[float] = []
            for index in range(SENTENCES):
                # A new sentence each time: a repeated one could be cached.
                text = f"Dies ist Satz {index}, gesprochen zum Vergleich der Wege."
                started = time.perf_counter()
                reply = client.post(
                    "/v1/synthesize", json={"profile_id": profile["id"], "text": text}
                )
                reply.raise_for_status()
                take = client.get(f"/v1/takes/{reply.json()['id']}/audio")
                take.raise_for_status()
                native.append(time.perf_counter() - started)

                started = time.perf_counter()
                reply = client.post(
                    "/v1/audio/speech",
                    json={
                        "model": "piper",
                        "voice": voice_name,
                        "input": text + " ",
                        "response_format": "wav",
                    },
                )
                reply.raise_for_status()
                openai.append(time.perf_counter() - started)

                started = time.perf_counter()
                with client.stream(
                    "POST",
                    "/v1/audio/speech",
                    json={
                        "model": "piper",
                        "voice": voice_name,
                        "input": f"{text} Und noch einmal, gestreamt. Ende.",
                        "response_format": "pcm",
                        "stream_format": "audio",
                    },
                ) as stream:
                    stream.raise_for_status()
                    chunks = stream.iter_bytes()
                    next(chunks)
                    first_chunk.append(time.perf_counter() - started)
                    # Read to the end: closing early would cut the take short.
                    for _ in chunks:
                        pass
        print(_summary("native /v1/synthesize + fetch the take", native))
        print(_summary("OpenAI /v1/audio/speech, wav", openai))
        overhead = statistics.median(openai) - statistics.median(native)
        print(f"median difference: {overhead * 1000:+.0f} ms")
        print(_summary("first chunk, streamed pcm", first_chunk))
    finally:
        resources.synthesis.close()
        server.should_exit = True
        thread.join(timeout=10)


def main() -> None:
    """Run both parts and print the numbers for docs/benchmarks.md."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--piper-python", required=True)
    parser.add_argument("--ffmpeg-dir", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--pieces-from")
    parser.add_argument("--data-dir")
    parser.add_argument(
        "--api-only", action="store_true", help="skip the project; time the routes"
    )
    args = parser.parse_args()

    m7 = _bench_m7()
    if args.api_only:
        settings, db, services = m7._setup(args)
        m7._project(settings, db)  # creates the voice; nothing is rendered
        services.synthesis.close()
        manifest = dataclasses.replace(
            m7.load_manifest(REPO / "services/engines/piper/manifest.yaml"),
            interpreter=str(Path(args.piper_python).resolve()),
        )
    else:
        settings, manifest = part_one(m7, args)
    part_two(settings, manifest, "Thorsten")


if __name__ == "__main__":
    main()
