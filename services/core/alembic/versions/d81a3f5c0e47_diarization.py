"""diarization

M8's schema (ADR-025): what a dub asked for in speakers, what diarization
found, and the voices handed to the speakers it found. Per-speaker speech
time and samples are derived from the lines, so nothing is stored per speaker.
Existing projects read as one speaker, which is what they were.

Revision ID: d81a3f5c0e47
Revises: c4f19a7e2b60
Create Date: 2026-12-07 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d81a3f5c0e47"
down_revision: str | None = "c4f19a7e2b60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "speakers_requested",
                sa.String(length=8),
                nullable=False,
                server_default="1",
            )
        )
        batch_op.add_column(sa.Column("diarization", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("voice_pool", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.drop_column("voice_pool")
        batch_op.drop_column("diarization")
        batch_op.drop_column("speakers_requested")
