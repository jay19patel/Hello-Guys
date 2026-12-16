"""add_tts_provider_config

Revision ID: i4d5e6f7a8b9
Revises: h3c4d5e6f7a8
Create Date: 2026-12-16 23:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "i4d5e6f7a8b9"
down_revision: str | Sequence[str] | None = "h3c4d5e6f7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add configurable TTS provider, URL, model, and API key columns to ai_configs."""
    with op.batch_alter_table("ai_configs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("tts_provider", sa.String(length=40), nullable=False, server_default="edge")
        )
        batch_op.add_column(
            sa.Column("tts_base_url", sa.String(length=255), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("tts_model", sa.String(length=100), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("tts_api_key_encrypted", sa.Text(), nullable=False, server_default="")
        )


def downgrade() -> None:
    """Remove configurable TTS provider columns from ai_configs."""
    with op.batch_alter_table("ai_configs", schema=None) as batch_op:
        batch_op.drop_column("tts_api_key_encrypted")
        batch_op.drop_column("tts_model")
        batch_op.drop_column("tts_base_url")
        batch_op.drop_column("tts_provider")
