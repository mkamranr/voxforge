"""Engine gateway: an engine process per network connection (ADR-018).

Standard library only. It is copied into every engine image, and an engine's
dependency set is exactly what ADR-011 exists to keep separate.
"""

from voxforge_engine_gateway.server import GatewayConfig, GatewayServer

__all__ = ["GatewayConfig", "GatewayServer"]
