"""Reusable SQLAlchemy 2.0 ORM column mixins."""

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, func
from sqlalchemy.orm import Mapped, mapped_column


def utc_now() -> datetime:
    """Return timezone-aware current UTC datetime."""
    return datetime.now(UTC)


class TimestampMixin:
    """Adds UTC created_at and updated_at columns to SQLAlchemy models."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class SingletonMixin:
    """Constrains a configuration table to a single row with id = 1."""

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)

    __table_args__ = (CheckConstraint("id = 1", name="singleton_id_is_one"),)
