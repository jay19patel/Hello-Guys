"""NotificationRepository implementation."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.workspace_ops.models.notification import GlobalNotification


class NotificationRepository(SQLAlchemyRepository[GlobalNotification, int]):
    """Data access for user inbox notifications."""

    model = GlobalNotification

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, GlobalNotification)

    async def exists_unread_for_url(self, user_id: int, url: str) -> bool:
        if not url:
            return False
        stmt = (
            select(GlobalNotification.id)
            .where(
                GlobalNotification.user_id == user_id,
                GlobalNotification.url == url,
                GlobalNotification.is_read.is_(False),
            )
            .limit(1)
        )
        res = await self._session.execute(stmt)
        return res.scalar_one_or_none() is not None

    async def list_for_user(
        self,
        user_id: int,
        *,
        unread_only: bool = False,
        category: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> Sequence[GlobalNotification]:
        stmt = select(GlobalNotification).where(GlobalNotification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(GlobalNotification.is_read.is_(False))
        if category:
            stmt = stmt.where(GlobalNotification.category == category)
        stmt = stmt.order_by(GlobalNotification.created_at.desc()).offset(offset).limit(limit)
        res = await self._session.execute(stmt)
        return res.scalars().all()

    async def count_for_user(
        self, user_id: int, *, unread_only: bool = False, category: str | None = None
    ) -> int:
        stmt = select(func.count(GlobalNotification.id)).where(
            GlobalNotification.user_id == user_id
        )
        if unread_only:
            stmt = stmt.where(GlobalNotification.is_read.is_(False))
        if category:
            stmt = stmt.where(GlobalNotification.category == category)
        res = await self._session.execute(stmt)
        return int(res.scalar_one())

    async def mark_read(self, user_id: int, ids: list[int] | None = None) -> int:
        stmt = (
            update(GlobalNotification)
            .where(
                GlobalNotification.user_id == user_id,
                GlobalNotification.is_read.is_(False),
            )
            .values(is_read=True, read_at=datetime.now(UTC))
        )
        if ids is not None:  # [] marks nothing; only None means "all"
            stmt = stmt.where(GlobalNotification.id.in_(ids))
        res = await self._session.execute(stmt)
        return int(getattr(res, "rowcount", 0) or 0)
