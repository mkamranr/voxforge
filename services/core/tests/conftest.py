"""Fixtures shared by the tests that need a synthesis stack.

Collected here when a third file wanted them. Three copies of "install a stub
model, build a manifest pointing at the fake engine, create a licensed voice
profile" is three places for the setup to drift from what the code expects, and
the drift shows up as one file's tests passing against a world the others do
not have.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine as DbEngine

from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.db import Base, VoiceProfile, create_database_engine, session_scope
from voxforge_core.db.jobs import Base as JobsBase
from voxforge_core.engines.manifest import Capabilities, EngineManifest
from voxforge_core.models.catalog import CATALOG, ModelSpec
from voxforge_core.models.manager import ModelManager
from voxforge_core.synthesis import SynthesisService

FAKE_DIR = Path(__file__).resolve().parent / "fake_engine"
SPEC: ModelSpec = CATALOG[0]

#: The engine gateway is stdlib-only and not a workspace member (ADR-018), so
#: tests that run engines behind it import it from source.
GATEWAY_SRC = Path(__file__).resolve().parents[2] / "engines" / "gateway" / "src"
if str(GATEWAY_SRC) not in sys.path:
    sys.path.insert(0, str(GATEWAY_SRC))

#: Starts a gateway in front of a fake engine module; returns its endpoint.
GatewayFactory = Callable[[str], str]


@pytest.fixture
def engine_gateway() -> Iterator[GatewayFactory]:
    """Run fake engines behind a real gateway on a real socket.

    The container runtime with the containers taken away: the same gateway
    code each engine image runs as its entrypoint, bound to loopback on a free
    port. Shut down however the test ends.
    """
    from voxforge_engine_gateway.server import GatewayConfig, GatewayServer

    servers: list[GatewayServer] = []

    def start(module: str) -> str:
        config = GatewayConfig(
            argv=(sys.executable, "-m", module),
            cwd=FAKE_DIR,
            # Generous: several tests restart an engine in quick succession.
            max_sessions=4,
            grace_seconds=2.0,
        )
        server = GatewayServer(("127.0.0.1", 0), config)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"127.0.0.1:{server.port}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointed at a throwaway data directory.

    Never the real ``~/.voxforge``: M0 shipped a bug that wrote to it during a
    test run, and every fixture that can touch the filesystem has been explicit
    since.
    """
    resolved = Settings(_env_file=None, data_dir=tmp_path / "data")
    resolved.ensure_data_dirs()
    return resolved


@pytest.fixture
def db(settings: Settings) -> DbEngine:
    """A database with every table, product and job alike.

    Both metadata sets, so a test that touches jobs does not have to know that
    they live in a second declarative module.
    """
    engine = create_database_engine(settings.database_path)
    Base.metadata.create_all(engine)
    JobsBase.metadata.create_all(engine)
    return engine


@pytest.fixture
def models(settings: Settings, db: DbEngine) -> ModelManager:
    """A manager with the catalog voice "installed" as a stub file.

    The stub engine never reads it; only ``require`` cares that it exists.
    """
    manager = ModelManager(settings.models_dir, db)
    directory = manager.install_dir(SPEC.engine_id, SPEC.key)
    directory.mkdir(parents=True, exist_ok=True)
    for file in SPEC.files:
        (directory / file.filename).write_bytes(b"stub")
    return manager


@pytest.fixture
def manifest() -> EngineManifest:
    """A manifest pointing at the fake TTS engine in this directory.

    ``sys.executable`` as the interpreter: the fake engine imports nothing the
    test venv does not already have, so it needs no environment of its own.
    """
    return EngineManifest(
        id="piper",
        kind="tts",
        languages=("en",),
        supports=Capabilities(),
        devices=("cpu",),
        platforms=("darwin-x86_64", "darwin-arm64", "linux-x86_64", "windows-x86_64"),
        license="GPL-3.0-or-later",
        interpreter=sys.executable,
        worker_module="tts_worker",
        source_dir=FAKE_DIR,
    )


@pytest.fixture
def profile(db: DbEngine) -> str:
    """A licensed voice profile, with the consent reference §6.1 requires."""
    with session_scope(db) as session:
        record = VoiceProfile(
            name="Narrator",
            engine_id=SPEC.engine_id,
            engine_voice_id=SPEC.key,
            consent_class=ConsentClass.LICENSED,
            consent_reference="Blizzard Challenge 2011 corpus",
        )
        session.add(record)
        session.flush()
        return record.id


@pytest.fixture
def service(
    settings: Settings, db: DbEngine, models: ModelManager, manifest: EngineManifest
) -> Iterator[SynthesisService]:
    """A synthesis service over the fake engine, stopped on the way out."""
    built = SynthesisService(
        settings=settings,
        db=db,
        models=models,
        manifest=manifest,
        repo_root=FAKE_DIR,
    )
    yield built
    built.close()
