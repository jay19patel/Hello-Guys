"""Repositories for PMS."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_repository import SQLAlchemyRepository
from app.modules.pms.models.pms_models import (
    Milestone,
    Project,
    ProjectMember,
    Task,
    TimeLog,
)


class ProjectRepository(SQLAlchemyRepository[Project, int]):
    model = Project

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Project)

    async def list_visible(
        self, *, user_id: int | None, is_admin: bool, offset: int = 0, limit: int = 20
    ) -> tuple[Sequence[Project], int]:
        stmt = select(Project)
        count_stmt = select(func.count(Project.id))
        if not is_admin and user_id is not None:
            member_subq = select(ProjectMember.project_id).where(ProjectMember.user_id == user_id)
            cond = or_(Project.owner_id == user_id, Project.id.in_(member_subq))
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)
        stmt = stmt.order_by(Project.created_at.desc()).offset(offset).limit(limit)
        items = (await self._session.execute(stmt)).scalars().all()
        total = int((await self._session.execute(count_stmt)).scalar_one())
        return items, total

    async def is_visible_to(self, project: Project, user_id: int) -> bool:
        if project.owner_id == user_id:
            return True
        stmt = select(ProjectMember.id).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user_id
        )
        return (await self._session.execute(stmt)).first() is not None


class TaskRepository(SQLAlchemyRepository[Task, int]):
    model = Task

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Task)

    async def health_counts(
        self, project_ids: list[int], today: date
    ) -> dict[int, tuple[int, int, int]]:
        """(total, done, overdue) leaf-task counts per project, in one query."""
        if not project_ids:
            return {}
        stmt = (
            select(
                Task.project_id,
                func.count(Task.id),
                func.count(Task.id).filter(Task.status == "done"),
                func.count(Task.id).filter(
                    Task.status != "done", Task.due_date.is_not(None), Task.due_date < today
                ),
            )
            .where(
                Task.project_id.in_(project_ids),
                Task.is_group.is_(False),
                Task.status != "cancelled",  # dropped work is neither open nor late
            )
            .group_by(Task.project_id)
        )
        rows = (await self._session.execute(stmt)).all()
        return {int(r[0]): (int(r[1]), int(r[2]), int(r[3])) for r in rows}

    async def list_for_project(self, project_id: int) -> Sequence[Task]:
        stmt = (
            select(Task)
            .where(Task.project_id == project_id)
            .order_by(Task.order.asc(), Task.id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def list_for_projects(self, project_ids: list[int]) -> Sequence[Task]:
        stmt = select(Task).where(Task.project_id.in_(project_ids))
        return (await self._session.execute(stmt)).scalars().all()

    async def check_no_cycle(self, task_id: int, new_parent_id: int) -> bool:
        """Walk ancestors upward to reject parent cycles."""
        curr: int | None = new_parent_id
        visited: set[int] = {task_id}
        while curr is not None:
            if curr in visited:
                return False
            visited.add(curr)
            row = await self._session.get(Task, curr)
            curr = row.parent_id if row else None
        return True

    async def sum_logged_hours(self, task_id: int) -> Decimal:
        stmt = select(func.coalesce(func.sum(TimeLog.hours), 0)).where(TimeLog.task_id == task_id)
        val = (await self._session.execute(stmt)).scalar_one()
        return Decimal(str(val))


class MilestoneRepository(SQLAlchemyRepository[Milestone, int]):
    model = Milestone

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Milestone)

    async def list_for_project(self, project_id: int) -> Sequence[Milestone]:
        stmt = (
            select(Milestone)
            .where(Milestone.project_id == project_id)
            .order_by(Milestone.due_date.asc(), Milestone.id.asc())
        )
        return (await self._session.execute(stmt)).scalars().all()

    async def list_for_projects(self, project_ids: list[int]) -> Sequence[Milestone]:
        stmt = (
            select(Milestone)
            .where(Milestone.project_id.in_(project_ids))
            .order_by(Milestone.due_date.is_(None), Milestone.due_date, Milestone.id)
        )
        return (await self._session.execute(stmt)).scalars().all()
