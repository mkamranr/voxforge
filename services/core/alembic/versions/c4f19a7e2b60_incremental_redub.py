"""incremental re-dub

M7's schema (ADR-023, ADR-024): the stored dependency graph on each segment,
its direction, the persistent voice track on the dub, and a voice per
speaker. Every new column is nullable or has a server default, so projects
from M6 upgrade in place and are rebuilt once on their first re-dub.

Revision ID: c4f19a7e2b60
Revises: b7e2c4d91a05
Create Date: 2026-11-27 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4f19a7e2b60"
down_revision: str | None = "b7e2c4d91a05"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEGMENT_COLUMNS = (
    ("direction", sa.Text()),
    ("direction_json", sa.Text()),
    ("translation_address", sa.String(length=64)),
    ("speech_address", sa.String(length=64)),
    ("fit_address", sa.String(length=64)),
    ("fitted_path", sa.Text()),
    ("placed_frame", sa.Integer()),
    ("placed_frames", sa.Integer()),
)


def upgrade() -> None:
    with op.batch_alter_table("dub", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "watermark", sa.Boolean(), nullable=False, server_default=sa.true()
            )
        )
        batch_op.add_column(
            sa.Column("watermark_disabled_reason", sa.Text(), nullable=True)
        )
        batch_op.add_column(sa.Column("has_video", sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column("bed_path", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("track_path", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("track_version", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column(
                "export_stale",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )

    with op.batch_alter_table("dub_segment", schema=None) as batch_op:
        for name, type_ in _SEGMENT_COLUMNS:
            batch_op.add_column(sa.Column(name, type_, nullable=True))

    op.create_table(
        "dub_speaker",
        sa.Column("dub_id", sa.String(length=32), nullable=False),
        sa.Column("speaker", sa.String(length=64), nullable=False),
        sa.Column("voice_profile_id", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["dub_id"],
            ["dub.id"],
            name=op.f("fk_dub_speaker_dub_id_dub"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["voice_profile_id"],
            ["voice_profile.id"],
            name=op.f("fk_dub_speaker_voice_profile_id_voice_profile"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("dub_id", "speaker", name=op.f("pk_dub_speaker")),
    )


def downgrade() -> None:
    op.drop_table("dub_speaker")
    with op.batch_alter_table("dub_segment", schema=None) as batch_op:
        for name, _type in reversed(_SEGMENT_COLUMNS):
            batch_op.drop_column(name)
    with op.batch_alter_table("dub", schema=None) as batch_op:
        for name in (
            "export_stale",
            "track_version",
            "track_path",
            "bed_path",
            "has_video",
            "watermark_disabled_reason",
            "watermark",
        ):
            batch_op.drop_column(name)
