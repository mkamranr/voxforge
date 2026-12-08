"""agent bindings

M10's schema (ADR-028): an MCP client name, the voice bound to it, and when
it was last seen.

Revision ID: f3a8d61c2e94
Revises: e5b2c9d04a17
Create Date: 2026-12-08 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import voxforge_core.db.base

revision: str = "f3a8d61c2e94"
down_revision: str | None = "e5b2c9d04a17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_binding",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("client_name", sa.String(length=200), nullable=False),
        sa.Column("profile_id", sa.String(length=32), nullable=True),
        sa.Column(
            "last_seen_at",
            voxforge_core.db.base.UtcDateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            voxforge_core.db.base.UtcDateTime(timezone=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["voice_profile.id"],
            name=op.f("fk_agent_binding_profile_id_voice_profile"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_binding")),
        sa.UniqueConstraint("client_name", name=op.f("uq_agent_binding_client_name")),
    )


def downgrade() -> None:
    op.drop_table("agent_binding")
