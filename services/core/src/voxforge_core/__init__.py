"""VoxForge core: configuration, paths, and shared primitives.

This package holds logic that is independent of any transport. The FastAPI
layer (``voxforge_api``), the CLI, and the worker all depend on it; it depends
on none of them.
"""

from voxforge_core.config import Settings, get_settings
from voxforge_core.paths import PathTraversalError, safe_join
from voxforge_core.version import __version__

__all__ = [
    "PathTraversalError",
    "Settings",
    "__version__",
    "get_settings",
    "safe_join",
]
