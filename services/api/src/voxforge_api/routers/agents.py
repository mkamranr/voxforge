"""Agents and their voices (ADR-028): what Settings > Agents reads and sets."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from voxforge_api.access import AccessClass, access
from voxforge_api.dependencies import ResourcesDep
from voxforge_core import agents

router = APIRouter(prefix="/v1/agents", tags=["agents"])


class AgentRead(BaseModel):
    """One agent name and its voice."""

    client_name: str
    profile_id: str | None
    profile_name: str | None
    last_seen_at: datetime | None


class BindRequest(BaseModel):
    """The voice to bind: a profile id or name."""

    voice: str = Field(min_length=1)


def _read(agent: agents.Agent) -> AgentRead:
    return AgentRead(
        client_name=agent.client_name,
        profile_id=agent.profile_id,
        profile_name=agent.profile_name,
        last_seen_at=agent.last_seen_at,
    )


@router.get("", summary="Agents seen over MCP, and their voices")
@access(AccessClass.ADMINISTRATION)
def list_agents(resources: ResourcesDep) -> list[AgentRead]:
    """Most recently seen first."""
    return [_read(agent) for agent in agents.list_agents(resources.db)]


@router.put("/{client_name}", summary="Bind a voice to an agent")
@access(AccessClass.ADMINISTRATION)
def bind_agent(
    client_name: str, payload: BindRequest, resources: ResourcesDep
) -> AgentRead:
    """Bind, creating the agent if it has not connected yet."""
    try:
        return _read(agents.bind(resources.db, client_name, payload.voice))
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error


@router.delete(
    "/{client_name}", status_code=status.HTTP_204_NO_CONTENT, summary="Unbind"
)
@access(AccessClass.ADMINISTRATION)
def unbind_agent(client_name: str, resources: ResourcesDep) -> None:
    """Remove the agent's voice. The agent is then asked for one again."""
    try:
        found = agents.unbind(resources.db, client_name)
    except ValueError as error:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
        ) from error
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "that agent has no voice bound")
