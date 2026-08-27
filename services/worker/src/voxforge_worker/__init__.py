"""The VoxForge job worker. See docs/decisions/ADR-015-worker-process.md."""

from voxforge_worker.loop import WorkerLoop

__all__ = ["WorkerLoop"]
