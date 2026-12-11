"""FollowUp and FollowUpChannel repositories."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.core.permissions import UserRole
from app.modules.auth_identity.models.user import User
from app.modules.workspace_ops.models.followup import FollowUp, FollowUpChannel


def local_day_bounds(now: datetime, tz: tzinfo) -> tuple[datetime, datetime]:
    """Bounds of the workspace-local day containing `now`, in UTC (SQLite stores UTC)."""
    local = now.astimezone(tz)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def visible_condition(user_id: int) -> Any:
    return or_(FollowUp.assigned_to_id == user_id, FollowUp.created_by_id == user_id)


class FollowUpChannelRepository(SQLAlchemyRepository[FollowUpChannel, int]):
    """Persistence for follow-up channels."""

    model = FollowUpChannel

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, FollowUpChannel)

    async def get_by_slug_or_name(self, slug: str, name: str) -> FollowUpChannel | None:
        stmt = select(FollowUpChannel).where(
            or_(FollowUpChannel.slug == slug, func.lower(FollowUpChannel.name) == name.lower())
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def list_all(self, *, include_inactive: bool = False) -> Sequence[FollowUpChannel]:
        stmt = select(FollowUpChannel).order_by(FollowUpChannel.name)
        if not include_inactive:
            stmt = stmt.where(FollowUpChannel.is_active.is_(True))
        return (await self._session.execute(stmt)).scalars().all()

    async def is_active_channel(self, channel_id: int) -> bool:
        stmt = select(FollowUpChannel.id).where(
            FollowUpChannel.id == channel_id, FollowUpChannel.is_active.is_(True)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None


class FollowUpRepository(SQLAlchemyRepository[FollowUp, int]):
    """Persistence and filtered queries for FollowUps."""

    model = FollowUp

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, FollowUp)

    async def is_team_member(self, user_id: int) -> bool:
        """Active Admin/Agent (Django roles.team()) — the only valid assignees."""
        stmt = select(User.id).where(
            User.id == user_id,
            User.is_active.is_(True),
            User.role.in_([UserRole.ADMIN.value, UserRole.AGENT.value]),
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def list_filtered(
        self,
        *,
        visible_to_user_id: int | None = None,
        assigned_to_id: int | None = None,
        status: str | None = None,
        priority: str | None = None,
        channel_id: int | None = None,
        query: str | None = None,
        tz: tzinfo = UTC,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[Sequence[FollowUp], int]:
        filters: list[Any] = []
        if visible_to_user_id is not None:
            filters.append(visible_condition(visible_to_user_id))
        if assigned_to_id is not None:
            filters.append(FollowUp.assigned_to_id == assigned_to_id)
        if priority:
            filters.append(FollowUp.priority == priority)
        if channel_id is not None:
            filters.append(FollowUp.channel_id == channel_id)
        if query and query.strip():
            like = f"%{query.strip()}%"
            filters.append(
                or_(
                    FollowUp.title.ilike(like),
                    FollowUp.note.ilike(like),
                    FollowUp.related_label.ilike(like),
                )
            )

        now = datetime.now(UTC)
        if status == "overdue":
            filters += [FollowUp.status == "pending", FollowUp.due_at < now]
        elif status == "today":
            day_start, day_end = local_day_bounds(now, tz)
            filters += [
                FollowUp.status == "pending",
                FollowUp.due_at >= day_start,
                FollowUp.due_at < day_end,
            ]
        elif status and status != "all":
            filters.append(FollowUp.status == status)

        order = (
            (FollowUp.due_at.asc(), FollowUp.id.desc())
            if status in (None, "pending", "overdue", "today")
            else (FollowUp.updated_at.desc(), FollowUp.id.desc())
        )
        stmt = select(FollowUp).where(*filters).order_by(*order).offset(offset).limit(limit)
        count_stmt = select(func.count(FollowUp.id)).where(*filters)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def get_stats(
        self,
        *,
        visible_to_user_id: int | None = None,
        assigned_to_id: int | None = None,
        tz: tzinfo = UTC,
    ) -> dict[str, int | None]:
        now = datetime.now(UTC)
        day_start, day_end = local_day_bounds(now, tz)
        pending = FollowUp.status == "pending"

        def _count(cond: Any) -> Any:
            return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)

        stmt = select(
            func.count(FollowUp.id),
            _count(pending),
            _count(and_(pending, FollowUp.due_at < now)),
            _count(and_(pending, FollowUp.due_at >= day_start, FollowUp.due_at < day_end)),
            _count(FollowUp.status == "done"),
            _count(FollowUp.status == "cancelled"),
        )
        if visible_to_user_id is not None:
            stmt = stmt.where(visible_condition(visible_to_user_id))
        if assigned_to_id is not None:
            stmt = stmt.where(FollowUp.assigned_to_id == assigned_to_id)
        total, n_pending, overdue, due_today, done, cancelled = (
            await self._session.execute(stmt)
        ).one()
        return {
            "pending": int(n_pending),
            "overdue": int(overdue),
            "due_today": int(due_today),
            "done": int(done),
            "cancelled": int(cancelled),
            "total": int(total),
            "completion_rate": round(done / total * 100) if total else None,
        }

    async def list_due_for_reminder(
        self, now: datetime, max_lead_minutes: int, limit: int = 200
    ) -> Sequence[FollowUp]:
        """Pending, un-notified items due within the max lead window (caller applies each lead)."""
        stmt = (
            select(FollowUp)
            .where(
                FollowUp.status == "pending",
                FollowUp.due_at.is_not(None),
                FollowUp.due_at <= now + timedelta(minutes=max_lead_minutes),
                FollowUp.notified_at.is_(None),
            )
            .order_by(FollowUp.due_at.asc())
            .limit(limit)
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def claim_for_notification(self, followup_id: int, now: datetime) -> bool:
        """Atomically mark notified so concurrent sweeps cannot both notify."""
        res = await self._session.execute(
            update(FollowUp)
            .where(FollowUp.id == followup_id, FollowUp.notified_at.is_(None))
            .values(notified_at=now)
            .execution_options(synchronize_session=False)
        )
        return bool(getattr(res, "rowcount", 0))
