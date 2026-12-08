"""Installed models, the catalog, and disk usage."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_core.models.catalog import CATALOG, find_model

router = APIRouter(prefix="/v1/models", tags=["models"])


class ModelRead(BaseModel):
    """A catalog entry and whether it is on disk."""

    engine_id: str
    key: str
    display_name: str
    languages: list[str]
    #: Recorded per model, not inherited from the engine (spec §5). A Piper
    #: voice is not GPL merely because Piper is.
    license: str
    size_bytes: int
    sample_rate: int
    installed: bool


class DiskUsageRead(BaseModel):
    """Bytes on disk, broken down by engine.

    Spec §9 asks the model cache to report usage per engine, so a user asking
    why the application is several gigabytes gets a useful answer rather than
    one number.
    """

    per_engine: dict[str, int]
    total_bytes: int


@router.get("", response_model=list[ModelRead], summary="List known models")
@access(AccessClass.CONSUMPTION)
async def list_models(resources: ResourcesDep) -> list[ModelRead]:
    """Every catalog entry, with whether it is on disk."""
    return [
        ModelRead(
            engine_id=spec.engine_id,
            key=spec.key,
            display_name=spec.display_name,
            languages=list(spec.languages),
            license=spec.license,
            size_bytes=spec.total_bytes,
            sample_rate=spec.sample_rate,
            installed=resources.models.is_installed(spec),
        )
        for spec in CATALOG
    ]


@router.get("/disk", response_model=DiskUsageRead, summary="Report disk usage")
@access(AccessClass.ADMINISTRATION)
async def disk_usage(resources: ResourcesDep) -> DiskUsageRead:
    """Report model-cache disk usage per engine."""
    usage = dict(resources.models.disk_usage())
    total = usage.pop("_total", 0)
    return DiskUsageRead(per_engine=usage, total_bytes=total)


@router.delete(
    "/{engine_id}/{key}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Uninstall a model",
)
@access(AccessClass.ADMINISTRATION)
async def uninstall_model(engine_id: str, key: str, resources: ResourcesDep) -> None:
    """Remove a model, refusing while a voice profile still claims it."""
    spec = find_model(engine_id, key)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such model in the catalog")

    if not resources.models.uninstall(spec):
        # Spec §4's safe eviction: another profile still claims these weights,
        # and removing them would break it.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "this model is in use by a voice profile and was not removed",
        )
