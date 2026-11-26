"""Console entry point: ``voxforge-api``.

Binds loopback only on a host, and the container's own interfaces inside a
container (ADR-018). There is no ``--host`` flag by design -- see
``voxforge_core.config``.
"""

from __future__ import annotations

import uvicorn

from voxforge_api.parent_watch import watch_parent_via_stdin
from voxforge_core import get_settings


def main() -> None:
    """Start the uvicorn server on the configured port."""
    watch_parent_via_stdin()
    settings = get_settings()
    uvicorn.run(
        "voxforge_api.app:create_app",
        factory=True,
        host=settings.bind_host,
        port=settings.port,
        log_level=settings.log_level,
        access_log=settings.log_level == "debug",
    )


if __name__ == "__main__":
    main()
