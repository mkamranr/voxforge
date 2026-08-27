"""What a job of a given kind is made of.

A job kind maps to an ordered list of stages, each a plain function. The runner
in :mod:`voxforge_core.jobs.runner` executes them; nothing here knows about
processes, and that is deliberate -- a stage should be callable from a test
without a worker, a queue, or a subprocess in sight.

See docs/decisions/ADR-015-worker-process.md.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from voxforge_core.jobs.store import JobStore

__all__ = [
    "JobCancelled",
    "JobContext",
    "JobDefinition",
    "JobRegistry",
    "StageDefinition",
    "StageFn",
]


class JobCancelled(RuntimeError):
    """Raised inside a stage when cancellation has been requested.

    An exception rather than a return value, so a stage that forgets to check
    still unwinds cleanly once something deeper does. The runner catches it and
    converts it to a cancelled job rather than a failed one -- the difference
    matters, because a failure is something to investigate and a cancellation
    is something the user asked for.
    """


@dataclass
class JobContext:
    """Everything a stage is given.

    Carries the store rather than a callback bundle so a stage can report
    per-item progress directly. That progress is the within-stage checkpoint
    (ADR-016), not decoration: a stage that never reports it can only be
    resumed from its own beginning.
    """

    job_id: str
    kind: str
    request: Mapping[str, Any]
    store: JobStore
    data_dir: Path
    #: Set by the runner before each stage, so ``progress`` needs no argument
    #: that the stage would only get wrong.
    position: int = 0
    #: Consulted by ``check_cancelled``. Injected so tests can drive it without
    #: a database round trip per item.
    is_cancelled: Callable[[], bool] = lambda: False

    def check_cancelled(self) -> None:
        """Raise :class:`JobCancelled` if the user has asked this to stop.

        Called between items in a loop. Not called *within* one item: a
        half-written take is worse than one extra second of work, and the
        durable write in ``checkpoints`` is what makes finishing the item safe.
        """
        if self.is_cancelled():
            raise JobCancelled(self.job_id)

    def declare_items(self, total: int) -> None:
        """Say how many items this stage will process.

        Called once, at the top of a looping stage. The count usually comes
        from the previous stage's output, which is not available when the job's
        stages are written.
        """
        self.store.stages.declare_items(self.job_id, self.position, total)

    def progress(self, items_done: int, message: str | None = None) -> None:
        """Record within-stage progress. Committed, not buffered."""
        self.store.stages.progress(self.job_id, self.position, items_done, message)

    def log(self, message: str, level: str = "info") -> None:
        """Append a line to the job's timeline."""
        self.store.log(self.job_id, message, level)


class StageFn(Protocol):
    """A stage: takes the context and the previous stage's output, returns its own.

    Positional-only. Without the ``/`` a protocol also demands matching
    *parameter names*, so a stage that ignores its predecessor and calls the
    argument ``_previous`` -- the convention this codebase uses everywhere else
    -- would not satisfy it. The runner always calls positionally, so the names
    were never part of the contract.
    """

    def __call__(
        self, context: JobContext, previous: Mapping[str, Any], /
    ) -> dict[str, Any]:
        """Do the work."""
        ...


class AddressFn(Protocol):
    """Computes a stage's content address from the inputs it will actually use."""

    def __call__(
        self, context: JobContext, previous: Mapping[str, Any], /
    ) -> str | None:
        """Return the address, or None for a stage that must always run."""
        ...


@dataclass(frozen=True)
class StageDefinition:
    """One step of a job."""

    name: str
    run: StageFn
    #: Returning None means "always run this stage". That is the honest answer
    #: for a stage whose inputs cannot be summarised -- claiming an address it
    #: does not have would let a resume skip work that needed doing, which is
    #: the one failure mode worse than repeating it.
    address: AddressFn | None = None
    #: Known up front only for stages whose item count does not depend on an
    #: earlier stage. The rest report it when they start.
    items_total: int | None = None


@dataclass(frozen=True)
class JobDefinition:
    """A job kind and the stages it runs, in order."""

    kind: str
    stages: tuple[StageDefinition, ...]

    def __post_init__(self) -> None:
        """Reject a definition that cannot be executed coherently."""
        if not self.stages:
            raise ValueError(f"job kind {self.kind!r} has no stages")
        names = [stage.name for stage in self.stages]
        if len(set(names)) != len(names):
            # Stages are addressed by position, but a duplicate name makes the
            # timeline unreadable and the logs ambiguous.
            raise ValueError(f"job kind {self.kind!r} has duplicate stage names")


@dataclass
class JobRegistry:
    """The known job kinds.

    An explicit registry rather than a module-level dict, so a test can build
    one with a single fake kind and never touch the real engines.
    """

    definitions: dict[str, JobDefinition] = field(default_factory=dict)

    def register(self, definition: JobDefinition) -> None:
        """Add a kind. Replacing one is an error, not an override."""
        if definition.kind in self.definitions:
            raise ValueError(f"job kind {definition.kind!r} is already registered")
        self.definitions[definition.kind] = definition

    def get(self, kind: str) -> JobDefinition:
        """The definition for a kind, or raise :class:`LookupError`."""
        try:
            return self.definitions[kind]
        except KeyError:
            known = ", ".join(sorted(self.definitions)) or "none"
            raise LookupError(
                f"no job definition for {kind!r}; registered kinds: {known}"
            ) from None

    def specs(self, kind: str) -> list[Any]:
        """The stage specs to create a job of this kind with."""
        from voxforge_core.jobs.records import StageSpec

        return [
            StageSpec(stage.name, stage.items_total) for stage in self.get(kind).stages
        ]
