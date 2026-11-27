"""dub voice and output

Stages 7 to 9 need to know which voice speaks the dub and where the finished
video went. Both are nullable: a dub without a voice is a subtitles-only dub,
and a dub has no output until stage 9 writes one.

Revision ID: b7e2c4d91a05
Revises: 028466ab964e
Create Date: 2026-11-26 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2c4d91a05"
down_revision: str | None = "028466ab964e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("voice_profile_id", sa.String(length=32), nullable=True)
        )
        batch_op.add_column(sa.Column("output_path", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_dub_voice_profile_id_voice_profile",
            "voice_profile",
            ["voice_profile_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.drop_constraint(
            "fk_dub_voice_profile_id_voice_profile", type_="foreignkey"
        )
        batch_op.drop_column("output_path")
        batch_op.drop_column("voice_profile_id")
