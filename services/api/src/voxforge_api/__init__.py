"""VoxForge HTTP API (FastAPI).

Transport layer only. Business logic belongs in ``voxforge_core`` and the
pipeline packages; routers here should stay thin enough to read in one screen.

The application factory is ``voxforge_api.app.create_app``. It is deliberately
not re-exported here: importing it at package scope would create a cycle with
the modules that read ``__version__``.
"""

from voxforge_api.version import __version__

__all__ = ["__version__"]
