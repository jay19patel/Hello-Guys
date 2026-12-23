"""fix_board_task_statuses

Revision ID: n9c0d1e2f3a4
Revises: m8b9c0d1e2f3
Create Date: 2026-12-23 18:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "n9c0d1e2f3a4"
down_revision: str | Sequence[str] | None = "m8b9c0d1e2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """The web board saved names the rest of the app does not know; those tasks got lost."""
    op.execute("UPDATE pms_tasks SET status = 'working' WHERE status = 'in_progress'")
    op.execute("UPDATE pms_tasks SET status = 'open' WHERE status = 'backlog'")


def downgrade() -> None:
    """Nothing to undo: both names were always valid."""
