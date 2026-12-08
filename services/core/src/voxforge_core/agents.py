"""Agents and the voices bound to them (ADR-028).

Shared by the MCP server, the ``/v1/agents`` routes and ``voxforge agents``,
so a binding made in any of them is the binding the others see.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.engine import Engine as DbEngine
from sqlalchemy.orm import Session

from voxforge_core.db.agents import AgentBinding
from voxforge_core.db.base import session_scope
from voxforge_core.db.models import VoiceProfile

__all__ = [
    "MAX_NAME_LENGTH",
    "Agent",
    "bind",
    "bound_profile",
    "list_agents",
    "seen",
    "unbind",
]

MAX_NAME_LENGTH: Final = 200


@dataclass(frozen=True, slots=True)
class Agent:
    """One agent name as Settings and the CLI show it."""

    client_name: str
    profile_id: str | None
    profile_name: str | None
    last_seen_at: datetime | None


def _clean(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("an agent name cannot be empty")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f"an agent name is at most {MAX_NAME_LENGTH} characters")
    return cleaned


def _row(session: Session, name: str) -> AgentBinding | None:
    statement = select(AgentBinding).where(AgentBinding.client_name == name)
    return session.scalars(statement).first()


def seen(db: DbEngine, name: str) -> None:
    """Record that ``name`` connected, creating its row on first sight."""
    cleaned = _clean(name)
    with session_scope(db) as session:
        row = _row(session, cleaned)
        if row is None:
            row = AgentBinding(client_name=cleaned)
            session.add(row)
        row.last_seen_at = datetime.now(UTC)


def bind(db: DbEngine, name: str, voice: str) -> Agent:
    """Bind ``name`` to the profile ``voice`` names (an id, or a name).

    Raises LookupError for a voice that does not exist or names two profiles.
    """
    cleaned = _clean(name)
    with session_scope(db) as session:
        profile = session.get(VoiceProfile, voice)
        if profile is None:
            named = list(
                session.scalars(select(VoiceProfile).where(VoiceProfile.name == voice))
            )
            if len(named) != 1:
                problem = "no voice" if not named else f"{len(named)} voices"
                raise LookupError(f"{problem} named {voice!r}; use a voice id")
            profile = named[0]
        row = _row(session, cleaned)
        if row is None:
            row = AgentBinding(client_name=cleaned)
            session.add(row)
        row.profile_id = profile.id
        return Agent(cleaned, profile.id, profile.name, row.last_seen_at)


def unbind(db: DbEngine, name: str) -> bool:
    """Remove ``name``'s binding. False when it had none."""
    with session_scope(db) as session:
        row = _row(session, _clean(name))
        if row is None or row.profile_id is None:
            return False
        row.profile_id = None
        return True


def bound_profile(db: DbEngine, name: str) -> str | None:
    """The profile id bound to ``name``, if any."""
    with session_scope(db) as session:
        row = _row(session, _clean(name))
        return row.profile_id if row is not None else None


def list_agents(db: DbEngine) -> list[Agent]:
    """Every agent seen or bound, most recently seen first."""
    with session_scope(db) as session:
        rows = session.execute(
            select(AgentBinding, VoiceProfile.name)
            .outerjoin(VoiceProfile, VoiceProfile.id == AgentBinding.profile_id)
            .order_by(AgentBinding.client_name)
        ).all()
        agents = [
            Agent(row.client_name, row.profile_id, profile_name, row.last_seen_at)
            for row, profile_name in rows
        ]
    epoch = datetime.min.replace(tzinfo=UTC)
    return sorted(agents, key=lambda agent: agent.last_seen_at or epoch, reverse=True)
