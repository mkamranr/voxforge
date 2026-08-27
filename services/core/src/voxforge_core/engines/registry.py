"""Engine discovery and job admission.

Spec section 5: the orchestrator "reads the manifest and **rejects** jobs an
engine cannot do, with an actionable error naming an engine that can. It never
silently substitutes."

The error messages here are the feature. A refusal that says only "unsupported"
leaves the user with nowhere to go; one that names the capability, the engines
that have it, and why the others were excluded is something they can act on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from voxforge_core.engines.manifest import (
    Capabilities,
    EngineManifest,
    current_platform_tag,
    load_manifest,
)

__all__ = ["EngineRegistry", "EngineRequest", "NoSuitableEngineError"]


@dataclass(frozen=True, slots=True)
class EngineRequest:
    """What a job needs from an engine."""

    kind: str
    language: str | None = None
    requires: Capabilities = field(default_factory=Capabilities)


class NoSuitableEngineError(LookupError):
    """No installed engine can do this job.

    The message names what was needed and what each candidate lacked, because
    "no suitable engine" on its own tells the user nothing they can change.
    """

    def __init__(self, request: EngineRequest, reasons: dict[str, str]) -> None:
        """Build the actionable message spec section 5 requires."""
        wanted = [f"kind={request.kind}"]
        if request.language is not None:
            wanted.append(f"language={request.language}")
        for name in ("cloning", "instruct", "streaming", "word_timestamps"):
            if getattr(request.requires, name):
                wanted.append(name)

        if reasons:
            detail = "; ".join(
                f"{engine} cannot: {why}" for engine, why in sorted(reasons.items())
            )
        else:
            detail = "no engines are installed"

        super().__init__(f"no engine satisfies {', '.join(wanted)}. {detail}")
        self.request = request
        self.reasons = reasons


class EngineRegistry:
    """The engines this installation knows about."""

    def __init__(self, manifests: list[EngineManifest] | None = None) -> None:
        """Create a registry, optionally pre-populated."""
        self._manifests: dict[str, EngineManifest] = {}
        for manifest in manifests or []:
            self.register(manifest)

    def register(self, manifest: EngineManifest) -> None:
        """Add an engine, replacing any earlier one with the same id."""
        self._manifests[manifest.id] = manifest

    def discover(self, root: Path) -> list[EngineManifest]:
        """Load every ``manifest.yaml`` under ``root``.

        A malformed manifest raises rather than being skipped. Skipping would
        make an engine silently absent, and "why is my engine not listed?" is a
        far worse question to debug than a startup error naming the file.
        """
        found: list[EngineManifest] = []
        for path in sorted(root.glob("*/manifest.yaml")):
            manifest = load_manifest(path)
            self.register(manifest)
            found.append(manifest)
        return found

    def get(self, engine_id: str) -> EngineManifest | None:
        """Look up one engine by id, or ``None`` if it is not registered."""
        return self._manifests.get(engine_id)

    def all(self) -> tuple[EngineManifest, ...]:
        """Every registered engine, in id order."""
        return tuple(self._manifests[key] for key in sorted(self._manifests))

    def candidates(self, request: EngineRequest) -> tuple[EngineManifest, ...]:
        """Engines that can do this job, best-effort ordered by id."""
        return tuple(
            manifest
            for manifest in self.all()
            if self._rejection_reason(manifest, request) is None
        )

    def select(self, request: EngineRequest) -> EngineManifest:
        """Pick an engine, or refuse with a message naming what was missing.

        Raises:
            NoSuitableEngineError: always with per-engine reasons attached.
        """
        reasons: dict[str, str] = {}
        for manifest in self.all():
            reason = self._rejection_reason(manifest, request)
            if reason is None:
                return manifest
            reasons[manifest.id] = reason

        raise NoSuitableEngineError(request, reasons)

    def engines_with(self, required: Capabilities, kind: str) -> tuple[str, ...]:
        """Ids of engines offering a capability, whatever their platform.

        Used to tell a user that the thing they want exists but not here --
        "cloning needs an engine you have not installed" beats "cloning is
        unsupported".
        """
        return tuple(
            manifest.id
            for manifest in self.all()
            if manifest.kind == kind and not manifest.missing_capabilities(required)
        )

    @staticmethod
    def _rejection_reason(
        manifest: EngineManifest, request: EngineRequest
    ) -> str | None:
        """Why this engine cannot serve this request, or None if it can."""
        if manifest.kind != request.kind:
            return f"is a {manifest.kind} engine, not {request.kind}"

        if not manifest.runs_here():
            return (
                f"does not support {current_platform_tag()} "
                f"(supports {', '.join(manifest.platforms)})"
            )

        if request.language is not None and not manifest.speaks(request.language):
            return (
                f"does not speak {request.language} "
                f"(speaks {', '.join(manifest.languages)})"
            )

        missing = manifest.missing_capabilities(request.requires)
        if missing:
            return f"lacks {', '.join(missing)}"

        return None
