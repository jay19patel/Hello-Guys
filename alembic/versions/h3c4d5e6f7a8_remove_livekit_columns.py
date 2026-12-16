"""remove_livekit_columns

Revision ID: h3c4d5e6f7a8
Revises: g2b3c4d5e6f7
Create Date: 2026-12-16 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "h3c4d5e6f7a8"
down_revision: str | Sequence[str] | None = "g2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop deprecated LiveKit columns from ai_configs."""
    with op.batch_alter_table("ai_configs", schema=None) as batch_op:
        batch_op.drop_column("livekit_api_secret_encrypted")
        batch_op.drop_column("livekit_api_key")
        batch_op.drop_column("livekit_public_url")
        batch_op.drop_column("livekit_url")


def downgrade() -> None:
    """Restore deprecated LiveKit columns on ai_configs."""
    with op.batch_alter_table("ai_configs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("livekit_url", sa.String(length=255), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column(
                "livekit_public_url", sa.String(length=255), nullable=False, server_default=""
            )
        )
        batch_op.add_column(
            sa.Column("livekit_api_key", sa.String(length=128), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column(
                "livekit_api_secret_encrypted", sa.Text(), nullable=False, server_default=""
            )
        )
