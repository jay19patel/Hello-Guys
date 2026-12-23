"""add_task_meetings_and_recordings

Revision ID: o0d1e2f3a4b5
Revises: n9c0d1e2f3a4
Create Date: 2026-12-23 19:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "o0d1e2f3a4b5"
down_revision: str | Sequence[str] | None = "n9c0d1e2f3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Link meetings to a project and task, and keep their audio."""
    for column in ("project_id", "task_id"):
        op.add_column("crm_meetings", sa.Column(column, sa.Integer(), nullable=True))
        op.create_index(f"ix_crm_meetings_{column}", "crm_meetings", [column])
    op.create_table(
        "crm_meeting_recordings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("meeting_id", sa.Integer(), nullable=False),
        sa.Column("file_path", sa.String(length=300), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.String(length=500), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["meeting_id"], ["crm_meetings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("meeting_id", "status"):
        op.create_index(
            f"ix_crm_meeting_recordings_{column}", "crm_meeting_recordings", [column]
        )


def downgrade() -> None:
    op.drop_table("crm_meeting_recordings")
    for column in ("task_id", "project_id"):
        op.drop_index(f"ix_crm_meetings_{column}", table_name="crm_meetings")
        op.drop_column("crm_meetings", column)
