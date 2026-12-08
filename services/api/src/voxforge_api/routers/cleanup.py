"""Cleanup configuration and discovery.

Split from the transcription router for size. Kept together because these three
routes share one concern: deciding whether, and to where, a transcript may be
sent. See ADR-014.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.transcription import (
    CleanupConfigRead,
    CleanupConfigWrite,
    DiscoveredServer,
)
from voxforge_core.cleanup.endpoint import classify_endpoint, describe_tier
from voxforge_core.cleanup.rules import apply_rules

router = APIRouter(prefix="/v1/cleanup", tags=["cleanup"])


@router.get("/config", response_model=CleanupConfigRead, summary="Read settings")
@access(AccessClass.ADMINISTRATION)
async def read_cleanup_config(resources: ResourcesDep) -> CleanupConfigRead:
    """Current cleanup settings. Never returns the API key."""
    return resources.cleanup_config_read()


@router.put("/config", response_model=CleanupConfigRead, summary="Update settings")
@access(AccessClass.ADMINISTRATION)
async def write_cleanup_config(
    payload: CleanupConfigWrite, resources: ResourcesDep
) -> CleanupConfigRead:
    """Update cleanup settings.

    Enabling a non-local endpoint requires ``acknowledged``. Enforced here
    rather than only in the interface, so a client that does not render the
    warning cannot skip it either.
    """
    if payload.enabled and payload.base_url:
        tier = classify_endpoint(payload.base_url)
        if tier.value != "local" and not payload.acknowledged:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                describe_tier(tier, payload.base_url) + " Set acknowledged to confirm.",
            )

    resources.cleanup_config_write(payload)
    return resources.cleanup_config_read()


@router.get(
    "/discover",
    response_model=list[DiscoveredServer],
    summary="Find local OpenAI-compatible servers",
)
@access(AccessClass.ADMINISTRATION)
async def discover(resources: ResourcesDep) -> list[DiscoveredServer]:
    """Probe loopback for Ollama, vLLM, and LM Studio.

    Loopback only. This runs unprompted when settings open, and scanning a
    network would be both surprising and rude.
    """
    from voxforge_core.cleanup.client import discover_local_servers

    return [
        DiscoveredServer(name=name, base_url=url, models=models)
        for name, url, models in discover_local_servers()
    ]


@router.post("/preview", summary="Preview the rules pass")
@access(AccessClass.CONSUMPTION)
async def preview_cleanup(
    payload: dict[str, str], resources: ResourcesDep
) -> dict[str, object]:
    """Run the rules pass on supplied text without storing anything.

    Local only -- this never contacts an endpoint. It exists so the settings
    screen can show what the replacement list actually does before it is
    applied to a real transcript.
    """
    text = payload.get("text", "")
    result = apply_rules(text, resources.cleanup_rules())
    return {"text": result.text, "changes": result.changes, "changed": result.changed}
