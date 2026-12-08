"""FastAPI application factory."""

from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from voxforge_api.access import Sharing, gate
from voxforge_api.dependencies import AppResources
from voxforge_api.mcp import build_server
from voxforge_api.mcp import install as install_mcp
from voxforge_api.middleware import trace_requests
from voxforge_api.openai_compat import (
    OpenAIError,
    handle_openai_error,
    handle_validation_error,
)
from voxforge_api.routers import (
    agents,
    batches,
    books,
    cleanup,
    dictation,
    dub_files,
    dub_review,
    dubs,
    health,
    jobs,
    models,
    observability,
    openai_audio,
    projects,
    sharing,
    synthesis,
    transcription,
    voices,
)
from voxforge_api.version import __version__
from voxforge_core import Settings, get_settings
from voxforge_core.jobs.maintenance import prune_events, recover_abandoned
from voxforge_core.jobs.store import JobStore
from voxforge_core.jobs.supervisor import WorkerProcess, WorkerStartError
from voxforge_core.processes import worker_alive
from voxforge_core.runtime import build_engine_services
from voxforge_core.telemetry import (
    JobStoreCollector,
    configure_logging,
    configure_tracing,
    metrics,
)

__all__ = ["create_app"]

logger = logging.getLogger("voxforge.api")

#: The Vite dev server.
_DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")

#: The packaged desktop app.
#:
#: This used to say a packaged build needs no CORS entry, because the UI is
#: served from the Tauri bundle and is therefore same-origin. That was wrong in
#: a way nothing caught until someone ran the packaged app: the tauri:// asset
#: protocol serves *bundled files*, not the API, so a same-origin request for
#: /healthz gets index.html back with a 200. The UI must call the backend by
#: its real address, which makes the request cross-origin and puts the webview
#: origin here.
#:
#: Both spellings are needed. macOS and Linux use the custom scheme; Windows
#: uses http://tauri.localhost because WebView2 will not register one.
_APP_ORIGINS = (
    "tauri://localhost",
    "http://tauri.localhost",
)

#: Still deliberately not a wildcard. Every entry is a fixed local origin, so
#: this stays a list a reader can check rather than a policy they must trust.
_ALLOWED_ORIGINS = (*_DEV_ORIGINS, *_APP_ORIGINS)


def build_resources(settings: Settings) -> AppResources:
    """Create the long-lived collaborators.

    Engine discovery and the services that use them come from
    ``voxforge_core.runtime``, shared with the M4 worker: both processes have
    to agree on which engine runs here, and two copies of that choice is two
    answers waiting to differ.

    Split out from the lifespan handler so tests can build these directly
    without running an application.
    """
    engines = build_engine_services(settings)
    return AppResources(
        settings=engines.settings,
        db=engines.db,
        models=engines.models,
        registry=engines.registry,
        repo_root=engines.repo_root,
        synthesis=engines.synthesis,
        transcription=engines.transcription,
        jobs=JobStore(engines.db),
    )


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown.

    Reads settings from ``app.state`` rather than calling ``get_settings()``.
    Calling the cached global here would ignore settings injected by
    ``create_app`` and touch the real ``~/.voxforge`` -- which, in tests, means
    writing to the developer's home directory.
    """
    settings: Settings = app.state.settings

    configure_logging(json_logs=settings.json_logs, level=settings.log_level)
    if settings.observability:
        configure_tracing()

    resources = build_resources(settings)
    app.state.resources = resources

    if settings.observability:
        # Job metrics come from the store, not from counters in this process.
        # The worker is where jobs actually run, and its registry is not this
        # one -- an endpoint serving only what the backend happened to see
        # would report nothing about the queue at all.
        metrics.register(JobStoreCollector(resources.db))

    if resources.jobs is not None:
        _recover_and_prune(resources)
        if settings.manage_worker:
            resources.worker = _start_worker(settings)
        else:
            logger.info("not managing a job worker (manage_worker is off)")

    try:
        yield
    finally:
        # Order matters: the worker first. It owns engine subprocesses of its
        # own, and stopping the backend's engines while a job is still using
        # its own would not help -- but leaving the worker running while the
        # backend goes would orphan the whole branch below it.
        if resources.worker is not None:
            resources.worker.stop()
        # Without these the engine subprocesses outlive the backend, which is
        # the orphan problem M0 solved one level up -- now with two engines.
        if resources.synthesis is not None:
            resources.synthesis.close()
        if resources.transcription is not None:
            resources.transcription.close()


def _recover_and_prune(resources: AppResources) -> None:
    """Startup housekeeping for the job store (ADR-016).

    Runs before a worker exists, so a job abandoned by the *previous* worker is
    back in the queue before the new one starts looking -- otherwise the new
    worker would idle past a job that is its to pick up.
    """
    recovered = recover_abandoned(resources.db, is_alive=_process_exists)
    if recovered:
        logger.info("requeued %d job(s) abandoned by a previous worker", len(recovered))

    pruned = prune_events(resources.db)
    if pruned:
        logger.info("pruned %d job event(s) past their retention", pruned)


def _process_exists(pid: int) -> bool:
    """Whether a pid is running.

    Advisory, and ADR-016 says so: pids are reused, so a job could in principle
    be left alone because an unrelated process inherited its number. The cost
    of that is a job that waits for the next restart; the cost of the opposite
    error -- requeueing a job whose worker is alive -- is two workers rendering
    the same thing.
    """
    return worker_alive(pid)


def _start_worker(settings: Settings) -> WorkerProcess | None:
    """Start the job worker, or explain why there is none.

    A backend without a worker still serves everything except job execution, so
    a missing worker binary is a warning rather than a failed startup: the user
    can still reach the settings screen that tells them to run bootstrap.
    """
    executable = Path(sys.executable).parent / "voxforge-worker"
    worker = WorkerProcess(
        executable, env={"VOXFORGE_DATA_DIR": str(settings.data_dir)}
    )
    try:
        worker.start()
    except WorkerStartError as error:
        logger.warning("job worker not started: %s", error)
        return None

    logger.info("job worker started (pid %s)", worker.pid)
    return worker


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    A factory rather than a module-level singleton so tests can construct an
    app with injected settings without mutating process state.
    """
    settings = settings if settings is not None else get_settings()

    # Exposed, the interactive docs are not served: they would be the one
    # path the gate does not stand in front of (ADR-029).
    docs = not settings.expose
    app = FastAPI(
        title="VoxForge",
        version=__version__,
        summary="Local-first voice and dubbing studio.",
        lifespan=_lifespan,
        # The gate runs for every route, after routing, WebSockets included.
        dependencies=[Depends(gate)],
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings
    app.state.sharing = Sharing()
    # OpenAI's error shape on /v1/audio/* only (ADR-027).
    app.add_exception_handler(OpenAIError, handle_openai_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)

    # Credentials stay disabled even when exposed: neither gate uses cookies,
    # so there is no ambient credential for a cross-origin page to borrow.
    origins = [
        *_ALLOWED_ORIGINS,
        *(settings.allowed_origins if settings.expose else ()),
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
    )

    app.dependency_overrides[get_settings] = lambda: settings

    app.include_router(health.router)
    app.include_router(jobs.router)

    # Mounted only behind the flag (ADR-017). A default installation does not
    # expose these paths at all, rather than exposing them and returning
    # nothing -- there is a difference between "off" and "empty" when someone
    # is deciding whether a port is safe to leave open.
    if settings.observability:
        app.include_router(observability.router)
        # Without this the backend records no spans of its own, and
        # /v1/debug/traces answers every question with an empty list -- jobs
        # run in the worker, whose buffer is not this one.
        app.middleware("http")(trace_requests)
    app.include_router(voices.router)
    app.include_router(synthesis.router)
    app.include_router(transcription.router)
    app.include_router(dictation.router)
    app.include_router(cleanup.router)
    app.include_router(models.router)
    app.include_router(dubs.router)
    app.include_router(dub_files.router)
    app.include_router(dub_review.router)
    app.include_router(books.router)
    app.include_router(batches.router)
    app.include_router(sharing.router)
    app.include_router(openai_audio.router)
    app.include_router(agents.router)
    app.include_router(projects.router)
    # Streamable HTTP at /mcp, gated like an administration route (ADR-028).
    app.state.mcp = build_server(lambda: app.state.resources)
    install_mcp(app, app.state.mcp, settings)

    return app
