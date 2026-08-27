"""Engine manifests, registry, and subprocess supervision.

See docs/decisions/ADR-011-engine-process-isolation.md and spec §5.
"""

from voxforge_core.engines.manifest import (
    Capabilities,
    EngineManifest,
    ManifestError,
    current_platform_tag,
    load_manifest,
)
from voxforge_core.engines.protocol import Method, Request, Response
from voxforge_core.engines.registry import (
    EngineRegistry,
    EngineRequest,
    NoSuitableEngineError,
)
from voxforge_core.engines.supervisor import (
    EngineCrashError,
    EngineProcess,
    EngineTimeoutError,
)

__all__ = [
    "Capabilities",
    "EngineCrashError",
    "EngineManifest",
    "EngineProcess",
    "EngineRegistry",
    "EngineRequest",
    "EngineTimeoutError",
    "ManifestError",
    "Method",
    "NoSuitableEngineError",
    "Request",
    "Response",
    "current_platform_tag",
    "load_manifest",
]
