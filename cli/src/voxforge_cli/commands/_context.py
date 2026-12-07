"""Shared context and engine lookup for every command.

Split out when commands.py crossed the 400-line limit (spec rule 4). The
grouping is by what a command *does* rather than alphabetically, so a reader
looking for "how does say work" has one file to open.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from voxforge_cli.output import Reporter
from voxforge_core.config import Settings
from voxforge_core.db.base import create_database_engine
from voxforge_core.db.models import Base
from voxforge_core.engines.registry import EngineRegistry
from voxforge_core.runtime import engines_root

__all__ = ["Context", "engine_manifest", "repo_root"]


@dataclass(slots=True)
class Context:
    """Everything a command needs, built once."""

    settings: Settings
    reporter: Reporter
    repo_root: Path

    def database(self) -> object:
        """Open the database, creating the schema on a first run."""
        engine = create_database_engine(self.settings.database_path)
        Base.metadata.create_all(engine)
        return engine


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pnpm-workspace.yaml").is_file():
            return parent
    return Path.cwd()


def _engine_manifest(repo_root: Path, kind: str = "tts") -> object | None:
    registry = EngineRegistry()
    directory = repo_root / "services" / "engines"
    if not directory.is_dir():
        return None
    registry.discover(directory)
    return next(
        (m for m in registry.all() if m.kind == kind and m.runs_here()),
        None,
    )


def repo_root() -> Path:
    """Walk up to the repository root.

    Development-only, matching the equivalent in the backend and the Tauri
    shell. A packaged build ships engines at a known location; that packaging
    is M11 work.
    """
    for parent in Path(__file__).resolve().parents:
        if (parent / "pnpm-workspace.yaml").is_file():
            return parent
    return Path.cwd()


def engine_manifest(
    root: Path, kind: str = "tts", settings: Settings | None = None
) -> object | None:
    """The first engine of ``kind`` that runs on this platform.

    Discovered where the backend discovers them, so the CLI inside the api
    container finds the image's manifests rather than a repository that is
    not there (ADR-018).
    """
    registry = EngineRegistry()
    directory = engines_root(settings or Settings(), root)
    if not directory.is_dir():
        return None
    registry.discover(directory)
    return next(
        (m for m in registry.all() if m.kind == kind and m.runs_here()),
        None,
    )
