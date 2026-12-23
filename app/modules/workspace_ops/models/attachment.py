"""Files and links attached to a project, task, meeting, deal or customer."""

from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.shared.mixins import TimestampMixin


class Attachment(TimestampMixin, Base):
    """A pointer only: the file itself lives in Google Drive (or wherever the link goes)."""

    __tablename__ = "workspace_attachments"
    __table_args__ = (Index("ix_workspace_attachments_target", "target_type", "target_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # sheet, doc, image, link...
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    # Set for files this app made in someone's Drive, so it may share them with colleagues.
    google_id: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    shared_with_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    added_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
