"""A voice per agent (ADR-028).

An agent is the client name an MCP client sends in ``initialize``. A row
exists once that name has connected, so Settings can offer the names that
have actually been seen; ``profile_id`` is set when the user binds one.

The name is the client's own claim, not a verified identity. A binding picks
a voice and grants nothing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from voxforge_core.db.base import Base, UtcDateTime

__all__ = ["AgentBinding"]


def _new_id() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(UTC)


class AgentBinding(Base):
    """One agent name, the voice bound to it if any, and when it was seen."""

    __tablename__ = "agent_binding"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    client_name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    #: Unbound when null. Deleting the profile unbinds rather than deleting
    #: the agent, which then asks again instead of speaking in someone else's.
    profile_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("voice_profile.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(timezone=True), nullable=False, default=_utcnow
    )
