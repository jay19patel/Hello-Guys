"""add_channel_token_health_and_public_reply

Revision ID: g2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-15 23:45:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "g2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "channel_accounts",
        sa.Column("token_type", sa.String(length=32), nullable=False, server_default=""),
    )
    op.add_column(
        "channel_accounts",
        sa.Column("token_is_valid", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "channel_accounts",
        sa.Column("token_data_access_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "channel_accounts",
        sa.Column("token_scopes_json", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "channel_accounts",
        sa.Column("token_error", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "channel_accounts",
        sa.Column("token_checked_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column(
        "channel_auto_reply_rules",
        sa.Column("public_reply", sa.String(length=300), nullable=False, server_default=""),
    )

    with op.batch_alter_table("channel_auto_reply_logs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("account_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("contact_id", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("media_id", sa.String(length=120), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("comment_text", sa.Text(), nullable=False, server_default="")
        )
        batch_op.create_index(
            batch_op.f("ix_channel_auto_reply_logs_account_id"), ["account_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_channel_auto_reply_logs_media_id"), ["media_id"], unique=False
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_channel_auto_reply_logs_account_id_channel_accounts"),
            "channel_accounts",
            ["account_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_channel_auto_reply_logs_contact_id_channel_contacts"),
            "channel_contacts",
            ["contact_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("channel_auto_reply_logs", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_channel_auto_reply_logs_contact_id_channel_contacts"),
            type_="foreignkey",
        )
        batch_op.drop_constraint(
            batch_op.f("fk_channel_auto_reply_logs_account_id_channel_accounts"),
            type_="foreignkey",
        )
        batch_op.drop_index(batch_op.f("ix_channel_auto_reply_logs_media_id"))
        batch_op.drop_index(batch_op.f("ix_channel_auto_reply_logs_account_id"))
        batch_op.drop_column("comment_text")
        batch_op.drop_column("media_id")
        batch_op.drop_column("contact_id")
        batch_op.drop_column("account_id")

    op.drop_column("channel_auto_reply_rules", "public_reply")

    op.drop_column("channel_accounts", "token_checked_at")
    op.drop_column("channel_accounts", "token_error")
    op.drop_column("channel_accounts", "token_scopes_json")
    op.drop_column("channel_accounts", "token_data_access_expires_at")
    op.drop_column("channel_accounts", "token_is_valid")
    op.drop_column("channel_accounts", "token_type")
