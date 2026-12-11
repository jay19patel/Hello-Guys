"""add_customer_and_project_profile_fields

Revision ID: d91f4b2c7e1a
Revises: c802ff1a38a5
Create Date: 2026-12-11 14:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d91f4b2c7e1a"
down_revision: str | Sequence[str] | None = "c802ff1a38a5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crm_customers",
        sa.Column("job_title", sa.String(length=120), nullable=False, server_default=""),
    )
    op.add_column(
        "crm_customers",
        sa.Column("industry", sa.String(length=100), nullable=False, server_default=""),
    )
    op.add_column(
        "crm_customers",
        sa.Column("country", sa.String(length=80), nullable=False, server_default=""),
    )
    op.add_column(
        "crm_customers",
        sa.Column("lifecycle_stage", sa.String(length=32), nullable=False, server_default="lead"),
    )
    op.add_column(
        "crm_customers",
        sa.Column("tags", sa.String(length=255), nullable=False, server_default=""),
    )
    op.add_column(
        "pms_projects",
        sa.Column("health", sa.String(length=24), nullable=False, server_default="on_track"),
    )


def downgrade() -> None:
    op.drop_column("pms_projects", "health")
    op.drop_column("crm_customers", "tags")
    op.drop_column("crm_customers", "lifecycle_stage")
    op.drop_column("crm_customers", "country")
    op.drop_column("crm_customers", "industry")
    op.drop_column("crm_customers", "job_title")
