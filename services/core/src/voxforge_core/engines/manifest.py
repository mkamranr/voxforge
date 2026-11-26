"""Engine capability manifests.

Spec section 5: every engine declares what it can do, and the orchestrator
"rejects jobs an engine cannot do, with an actionable error naming an engine
that can. It never silently substitutes."

Silent substitution is the specific behaviour being designed against. An engine
that quietly falls back to a different voice, or drops word timestamps a caller
asked for, produces output that looks fine and is wrong -- and the caller finds
out much later, from the result rather than from an error.
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

import yaml

__all__ = [
    "Capabilities",
    "EngineKind",
    "EngineManifest",
    "ManifestError",
    "Runtime",
    "current_platform_tag",
    "engine_runtime",
    "load_manifest",
]

EngineKind = str

#: How engines are reached (ADR-018). ``host``: spawned as local subprocesses
#: from their own virtual environments, which is how the test suite runs them.
#: ``container``: each behind a gateway in its own container.
Runtime = Literal["host", "container"]

RUNTIME_ENV: Final[str] = "VOXFORGE_RUNTIME"


class ManifestError(ValueError):
    """A manifest is missing something required, or declares something unknown."""


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What an engine supports.

    Every field defaults to False. An engine that does not mention a capability
    does not have it -- absence must never read as "probably yes", because the
    orchestrator's whole job is refusing work an engine cannot do.
    """

    cloning: bool = False
    instruct: bool = False
    streaming: bool = False
    word_timestamps: bool = False

    @classmethod
    def from_mapping(cls, data: dict[str, Any] | None) -> Capabilities:
        """Build from a manifest's ``supports`` block, rejecting unknown keys."""
        if data is None:
            return cls()
        known = {"cloning", "instruct", "streaming", "word_timestamps"}
        unknown = set(data) - known
        if unknown:
            raise ManifestError(f"unknown capabilities: {sorted(unknown)}")
        return cls(**{key: bool(value) for key, value in data.items()})


@dataclass(frozen=True, slots=True)
class EngineManifest:
    """A declared engine, as loaded from ``manifest.yaml``."""

    id: str
    kind: EngineKind
    #: BCP-47 language tags, or the literal ``model-dependent``.
    languages: tuple[str, ...]
    supports: Capabilities
    devices: tuple[str, ...]
    platforms: tuple[str, ...]
    license: str
    gated: bool = False
    ram_gb_min: float = 0.0
    vram_gb_min: float = 0.0
    #: Interpreter that runs this engine's worker. Absolute, or relative to the
    #: repository root. Engines have their own environments (ADR-011).
    interpreter: str = ""
    #: Module the worker is started as, e.g. ``voxforge_engine_piper``.
    worker_module: str = ""
    #: ``host:port`` of this engine's gateway in the container runtime
    #: (ADR-018), e.g. ``engine-piper:7700``. Only one of ``interpreter`` and
    #: ``endpoint`` is used, and the runtime decides which.
    endpoint: str = ""
    #: Directory the manifest was loaded from.
    source_dir: Path = field(default=Path(), compare=False)

    @property
    def language_independent(self) -> bool:
        """Whether the engine's languages depend on the loaded model."""
        return self.languages == ("model-dependent",)

    def speaks(self, language: str) -> bool:
        """Whether this engine can speak a language tag.

        Matches on the primary subtag, so an engine declaring ``en`` serves a
        request for ``en-GB``. The reverse also holds: declaring ``en-US``
        serves ``en``, because refusing that would be pedantry a user cannot act
        on.
        """
        if self.language_independent:
            return True
        wanted = language.lower().split("-")[0]
        return any(tag.lower().split("-")[0] == wanted for tag in self.languages)

    def runs_here(self) -> bool:
        """Whether this engine supports the current platform."""
        return current_platform_tag() in self.platforms

    def missing_capabilities(self, required: Capabilities) -> tuple[str, ...]:
        """Capabilities the caller needs that this engine lacks."""
        missing: list[str] = []
        for name in ("cloning", "instruct", "streaming", "word_timestamps"):
            if getattr(required, name) and not getattr(self.supports, name):
                missing.append(name)
        return tuple(missing)


def engine_runtime(environ: dict[str, str] | None = None) -> Runtime:
    """The runtime engines are reached through, from ``VOXFORGE_RUNTIME``.

    Unset means ``host``. Anything other than the two known values is an
    error rather than a fallback: guessing ``host`` inside a container would
    look for an interpreter that is not there and report *that*, which points
    nowhere near the typo that caused it.
    """
    source = os.environ if environ is None else environ
    value = source.get(RUNTIME_ENV, "host").strip().lower() or "host"
    if value == "host":
        return "host"
    if value == "container":
        return "container"
    raise ManifestError(f"{RUNTIME_ENV} must be 'host' or 'container', got {value!r}")


def current_platform_tag() -> str:
    """``os-arch``, matching the manifest ``platforms`` vocabulary.

    The same string the health endpoint reports, so a capability mismatch can be
    diagnosed from a bug report without asking the user to run anything.
    """
    machine = platform.machine()
    # Bound to a local first: mypy narrows `sys.platform` to whichever platform
    # it is checking on, which makes the other branches -- and the fallback --
    # look unreachable. The runtime needs all of them.
    system: str = sys.platform

    # Apple reports arm64; the manifest vocabulary and Rust both say aarch64 on
    # Linux. Normalised so one tag means one thing.
    if system == "darwin":
        return f"darwin-{'arm64' if machine == 'arm64' else 'x86_64'}"
    if system.startswith("linux"):
        return f"linux-{'aarch64' if machine in {'aarch64', 'arm64'} else 'x86_64'}"
    if system.startswith("win"):
        return "windows-x86_64"
    return f"{system}-{machine}"


_REQUIRED = ("id", "kind", "languages", "devices", "platforms", "license")


def load_manifest(path: Path) -> EngineManifest:
    """Load and validate a manifest file.

    Raises rather than filling in defaults for missing required fields. A
    manifest that silently defaults is a manifest that lies about the engine,
    and every downstream refusal decision is made from it.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ManifestError(f"{path}: invalid YAML: {error}") from error

    if not isinstance(raw, dict):
        raise ManifestError(f"{path}: expected a mapping at the top level")

    missing = [key for key in _REQUIRED if key not in raw]
    if missing:
        raise ManifestError(f"{path}: missing required keys: {missing}")

    memory = raw.get("memory") or {}
    if not isinstance(memory, dict):
        raise ManifestError(f"{path}: 'memory' must be a mapping")

    languages = raw["languages"]
    if not isinstance(languages, list) or not languages:
        raise ManifestError(f"{path}: 'languages' must be a non-empty list")

    return EngineManifest(
        id=str(raw["id"]),
        kind=str(raw["kind"]),
        languages=tuple(str(tag) for tag in languages),
        supports=Capabilities.from_mapping(raw.get("supports")),
        devices=tuple(str(device) for device in raw["devices"]),
        platforms=tuple(str(tag) for tag in raw["platforms"]),
        license=str(raw["license"]),
        gated=bool(raw.get("gated", False)),
        ram_gb_min=float(memory.get("ram_gb_min", 0)),
        vram_gb_min=float(memory.get("vram_gb_min", 0)),
        interpreter=str(raw.get("interpreter", "")),
        worker_module=str(raw.get("worker_module", "")),
        endpoint=str(raw.get("endpoint", "")),
        source_dir=path.parent,
    )
