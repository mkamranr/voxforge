"""Voice profile CRUD.

Every profile carries a consent record, and there is no route that creates one
without it. Spec §6.1 is satisfied by the shape of the API, not by validation
that a future endpoint could forget.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_api.schemas.voices import (
    VoiceProfileCreate,
    VoiceProfileRead,
    VoiceProfileUpdate,
)
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile

router = APIRouter(prefix="/v1/voices", tags=["voices"])


def _to_read(profile: VoiceProfile) -> VoiceProfileRead:
    return VoiceProfileRead(
        id=profile.id,
        name=profile.name,
        engine_id=profile.engine_id,
        engine_voice_id=profile.engine_voice_id,
        consent_class=profile.consent_class,
        consent_reference=profile.consent_reference,
        settings=json.loads(profile.settings_json or "{}"),
        imported_from=profile.imported_from,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


@router.get("", response_model=list[VoiceProfileRead], summary="List voice profiles")
@access(AccessClass.CONSUMPTION)
async def list_voices(resources: ResourcesDep) -> list[VoiceProfileRead]:
    """Every voice profile, by name."""
    with session_scope(resources.db) as session:
        return [
            _to_read(profile)
            for profile in session.scalars(
                select(VoiceProfile).order_by(VoiceProfile.name)
            )
        ]


@router.post(
    "",
    response_model=VoiceProfileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a voice profile",
)
@access(AccessClass.ADMINISTRATION)
async def create_voice(
    payload: VoiceProfileCreate, resources: ResourcesDep
) -> VoiceProfileRead:
    """Create a profile. The consent record is not optional."""
    profile = VoiceProfile(
        name=payload.name,
        engine_id=payload.engine_id,
        engine_voice_id=payload.engine_voice_id,
        consent_class=payload.consent_class,
        consent_reference=(payload.consent_reference or "").strip() or None,
        settings_json=json.dumps(payload.settings),
    )

    try:
        with session_scope(resources.db) as session:
            session.add(profile)
            session.flush()
            session.expunge(profile)
    except IntegrityError as error:
        # Almost always the unique name. Reported as a conflict rather than a
        # 500, because it is the user's input that needs changing.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"a voice profile named {payload.name!r} already exists",
        ) from error

    return _to_read(profile)


@router.get("/{profile_id}", response_model=VoiceProfileRead, summary="Get one profile")
@access(AccessClass.CONSUMPTION)
async def get_voice(profile_id: str, resources: ResourcesDep) -> VoiceProfileRead:
    """One profile by id."""
    with session_scope(resources.db) as session:
        profile = session.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such voice profile")
        return _to_read(profile)


@router.patch(
    "/{profile_id}", response_model=VoiceProfileRead, summary="Update a profile"
)
@access(AccessClass.ADMINISTRATION)
async def update_voice(
    profile_id: str, payload: VoiceProfileUpdate, resources: ResourcesDep
) -> VoiceProfileRead:
    """Update a profile.

    The consent class cannot be changed here, deliberately. Every take already
    generated records the class that applied when it was made, and letting the
    profile's claim drift away from those manifests would make them lie.
    Recording a different provenance means creating a different profile.
    """
    with session_scope(resources.db) as session:
        profile = session.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such voice profile")

        if payload.name is not None:
            profile.name = payload.name.strip()
        if payload.settings is not None:
            profile.settings_json = json.dumps(payload.settings)
        if payload.consent_reference is not None:
            profile.consent_reference = payload.consent_reference.strip() or None

        session.flush()
        session.expunge(profile)
        return _to_read(profile)


@router.delete(
    "/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a profile and its takes",
)
@access(AccessClass.ADMINISTRATION)
async def delete_voice(profile_id: str, resources: ResourcesDep) -> None:
    """Delete a profile and, by cascade, its takes."""
    with session_scope(resources.db) as session:
        profile = session.get(VoiceProfile, profile_id)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such voice profile")
        session.delete(profile)
