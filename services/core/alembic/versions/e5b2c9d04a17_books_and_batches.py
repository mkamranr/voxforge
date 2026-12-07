"""books and batches

M9's schema (ADR-026). A book is stored as its script: chapters and
paragraphs are parsed from it, so they have no tables. A batch lists the jobs
it queued, so the job table is untouched.

Revision ID: e5b2c9d04a17
Revises: d81a3f5c0e47
Create Date: 2026-12-07 14:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import voxforge_core.db.base

revision: str = "e5b2c9d04a17"
down_revision: str | None = "d81a3f5c0e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "book",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("author", sa.String(length=255), nullable=False),
        sa.Column("source_kind", sa.String(length=16), nullable=False),
        sa.Column("source_label", sa.String(length=255), nullable=False),
        sa.Column("script", sa.Text(), nullable=False),
        sa.Column("cast_json", sa.Text(), nullable=False),
        sa.Column("import_notes", sa.Text(), nullable=True),
        sa.Column("cover_path", sa.Text(), nullable=True),
        sa.Column("watermark", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("watermark_disabled_reason", sa.Text(), nullable=True),
        sa.Column("export_path", sa.Text(), nullable=True),
        sa.Column("export_address", sa.String(length=64), nullable=True),
        sa.Column("last_job_id", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            voxforge_core.db.base.UtcDateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            voxforge_core.db.base.UtcDateTime(timezone=True),
            nullable=False,
        ),
        sa.CheckConstraint(
            "watermark OR watermark_disabled_reason IS NOT NULL",
            name="ck_book_watermark_reason",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_book")),
    )
    with op.batch_alter_table("book", schema=None) as batch_op:
        batch_op.create_index("ix_book_created", ["created_at"], unique=False)

    op.create_table(
        "batch",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("items_json", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            voxforge_core.db.base.UtcDateTime(timezone=True),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batch")),
    )
    with op.batch_alter_table("batch", schema=None) as batch_op:
        batch_op.create_index("ix_batch_created", ["created_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("batch", schema=None) as batch_op:
        batch_op.drop_index("ix_batch_created")
    op.drop_table("batch")
    with op.batch_alter_table("book", schema=None) as batch_op:
        batch_op.drop_index("ix_book_created")
    op.drop_table("book")
