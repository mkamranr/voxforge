"""dubs and their segments

Segments are rows rather than a JSON column, unlike transcripts. Gap G1's
incremental re-dub looks a segment up by content address to regenerate just
that one, and an address that cannot be indexed is not an address.

Revision ID: 028466ab964e
Revises: d83a1ff5a6e3
Create Date: 2026-08-28 09:31:56.854401+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "028466ab964e"
down_revision: str | None = "d83a1ff5a6e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dub",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("source_label", sa.String(length=255), nullable=False),
        sa.Column("source_language", sa.String(length=16), nullable=True),
        sa.Column("target_language", sa.String(length=16), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("separate", sa.Boolean(), nullable=False),
        sa.Column("bed_level", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "bed_level >= 0.0 AND bed_level <= 1.0", name="ck_dub_bed_level_range"
        ),
        sa.CheckConstraint("duration_seconds > 0", name="ck_dub_duration_positive"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.create_index("ix_dub_created", ["created_at"], unique=False)

    op.create_table(
        "dub_segment",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("dub_id", sa.String(length=32), nullable=False),
        sa.Column("index", sa.Integer(), nullable=False),
        sa.Column("start_seconds", sa.Float(), nullable=False),
        sa.Column("end_seconds", sa.Float(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("literal_text", sa.Text(), nullable=True),
        sa.Column("critique", sa.Text(), nullable=True),
        sa.Column("adapted_text", sa.Text(), nullable=True),
        sa.Column("speaker", sa.String(length=64), nullable=False),
        sa.Column("content_address", sa.String(length=64), nullable=False),
        sa.Column("take_id", sa.String(length=32), nullable=True),
        sa.Column("fitted_seconds", sa.Float(), nullable=True),
        sa.Column("edited", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "end_seconds >= start_seconds", name="ck_dub_segment_span_forward"
        ),
        sa.ForeignKeyConstraint(["dub_id"], ["dub.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["take_id"],
            ["take.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dub_id", "index", name="uq_dub_segment_index"),
    )
    with op.batch_alter_table("dub_segment", schema=None) as batch_op:
        batch_op.create_index(
            "ix_dub_segment_address", ["content_address"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("dub_segment", schema=None) as batch_op:
        batch_op.drop_index("ix_dub_segment_address")

    op.drop_table("dub_segment")
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.drop_index("ix_dub_created")

    op.drop_table("dub")
