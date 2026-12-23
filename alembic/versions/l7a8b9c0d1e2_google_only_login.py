"""google_only_login

Revision ID: l7a8b9c0d1e2
Revises: k6f7a8b9c0d1
Create Date: 2026-12-23 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "l7a8b9c0d1e2"
down_revision: str | Sequence[str] | None = "k6f7a8b9c0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _text(name: str, length: int) -> sa.Column:
    return sa.Column(name, sa.String(length=length), nullable=False, server_default="")


def upgrade() -> None:
    """Google identity + profile fields on users, per-user Google tokens, no passwords.

    Plain ALTERs only: batch mode would rebuild `users`, and dropping the old table with
    foreign_keys=ON deletes or nulls every row that points at a user.
    """
    op.add_column("users", sa.Column("google_sub", sa.String(length=64), nullable=True))
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)
    op.add_column("users", _text("avatar_url", 500))
    op.add_column("users", _text("phone", 32))
    op.add_column("users", _text("job_title", 120))
    op.add_column("users", _text("about", 500))
    op.drop_column("users", "hashed_password")
    # Sessions opened with a password end here; everyone signs in with Google once.
    op.execute("UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE revoked_at IS NULL")

    op.add_column("google_files", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.create_index("ix_google_files_owner_user_id", "google_files", ["owner_user_id"])
    op.create_table(
        "google_user_accounts",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("refresh_token_encrypted", sa.Text(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("scopes_json", sa.JSON(), nullable=False),
        sa.Column("calendar_id", sa.String(length=255), nullable=False),
        sa.Column("root_folder_id", sa.String(length=255), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    """Back to password columns; old hashes are gone, so passwords must be set again."""
    op.drop_table("google_user_accounts")
    op.drop_index("ix_google_files_owner_user_id", table_name="google_files")
    op.drop_column("google_files", "owner_user_id")
    op.add_column("users", _text("hashed_password", 255))
    for name in ("about", "job_title", "phone", "avatar_url"):
        op.drop_column("users", name)
    op.drop_index("ix_users_google_sub", table_name="users")
    op.drop_column("users", "google_sub")
