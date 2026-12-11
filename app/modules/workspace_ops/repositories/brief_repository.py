"""Brief and BriefCategory repositories."""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.workspace_ops.models.brief import Brief, BriefCategory


class BriefCategoryRepository(SQLAlchemyRepository[BriefCategory, int]):
    """Persistence for brief categories."""

    model = BriefCategory

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, BriefCategory)


class BriefRepository(SQLAlchemyRepository[Brief, int]):
    """Persistence and target lookup for workspace briefs."""

    model = Brief

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Brief)

    async def list_filtered(
        self,
        *,
        status: str | None = None,
        target_type: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[Sequence[Brief], int]:
        stmt = select(Brief)
        count_stmt = select(func.count(Brief.id))
        # Django parity: archived briefs are hidden unless asked for explicitly.
        status_cond = Brief.status == status if status else Brief.status != "archived"
        stmt = stmt.where(status_cond)
        count_stmt = count_stmt.where(status_cond)
        if target_type:
            stmt = stmt.where(Brief.target_type == target_type)
            count_stmt = count_stmt.where(Brief.target_type == target_type)

        stmt = (
            stmt.order_by(Brief.is_pinned.desc(), Brief.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total
