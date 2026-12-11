"""PMS Project, WBS TaskTree, Milestone, Kanban Board, and TimeLog services."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from app.core.base_service import BaseService
from app.core.exceptions import ValidationError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.pms.exceptions import (
    ProjectNotFoundError,
    TaskCycleError,
    TaskNotFoundError,
    TreeLimitExceededError,
)
from app.modules.pms.models.pms_models import (
    Milestone,
    Project,
    ProjectMember,
    Task,
    TimeLog,
)
from app.modules.pms.repositories.pms_repository import (
    MilestoneRepository,
    ProjectRepository,
    TaskRepository,
)
from app.shared.schemas import Page, PageParams


@dataclass(slots=True)
class TaskNodeInput:
    title: str
    description: str = ""
    priority: str = "medium"
    expected_hours: Decimal = Decimal("0.00")
    children: list["TaskNodeInput"] = field(default_factory=list)


class ProjectService(BaseService):
    """Manages Projects, Milestones, Tasks, WBS trees <=200 nodes, Kanban, and TimeLogs."""

    MAX_TREE_SIZE = 200
    BOARD_COLUMNS: tuple[str, ...] = ("open", "working", "review", "done", "cancelled")

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        projects: ProjectRepository,
        tasks: TaskRepository,
        milestones: MilestoneRepository,
    ) -> None:
        self._uow = uow
        self._projects = projects
        self._tasks = tasks
        self._milestones = milestones

    async def create_project(
        self,
        *,
        name: str,
        description: str = "",
        health: str = "on_track",
        customer_id: int | None = None,
        opportunity_id: int | None = None,
        budget: Decimal = Decimal("0.00"),
        start_date: date | None = None,
        due_date: date | None = None,
        owner_id: int | None = None,
    ) -> Project:
        project = Project(
            name=name.strip(),
            description=description,
            health=health or "on_track",
            customer_id=customer_id,
            opportunity_id=opportunity_id,
            budget=budget,
            start_date=start_date,
            due_date=due_date,
            owner_id=owner_id,
        )
        await self._projects.add(project)
        if owner_id is not None:
            self._uow.session.add(ProjectMember(project_id=project.id, user_id=owner_id))
        await self._uow.commit()
        return project

    async def list_projects(
        self, *, actor: AuthenticatedPrincipal, params: PageParams
    ) -> Page[Project]:
        items, total = await self._projects.list_visible(
            user_id=actor.user_id,
            is_admin=actor.role == UserRole.ADMIN,
            offset=params.offset,
            limit=params.page_size,
        )
        return self.paginate(list(items), total, params)

    async def get_project(self, project_id: int, actor: AuthenticatedPrincipal) -> Project:
        """Admins see every project; others only projects they own or are members of."""
        project = await self._projects.get_by_id(project_id)
        if project is None or (
            actor.role != UserRole.ADMIN
            and not await self._projects.is_visible_to(project, actor.user_id)
        ):
            raise ProjectNotFoundError(f"Project {project_id} not found.")
        return project

    async def _get_task(self, task_id: int, actor: AuthenticatedPrincipal) -> Task:
        task = await self._tasks.get_by_id(task_id)
        if task is None:
            raise TaskNotFoundError(f"Task {task_id} not found.")
        try:
            await self.get_project(task.project_id, actor)
        except ProjectNotFoundError:
            raise TaskNotFoundError(f"Task {task_id} not found.") from None
        return task

    async def _get_group_parent(self, project_id: int, parent_id: int) -> Task:
        """Parent must exist in the same project; it becomes a group (as Django's create_tree)."""
        parent = await self._tasks.get_by_id(parent_id)
        if parent is None or parent.project_id != project_id:
            raise TaskNotFoundError(f"Parent task {parent_id} not found in project {project_id}.")
        parent.is_group = True
        return parent

    async def add_milestone(
        self,
        *,
        project_id: int,
        title: str,
        actor: AuthenticatedPrincipal,
        due_date: date | None = None,
    ) -> Milestone:
        await self.get_project(project_id, actor)
        ms = Milestone(project_id=project_id, title=title.strip(), due_date=due_date)
        await self._milestones.add(ms)
        await self._uow.commit()
        return ms

    async def create_task(
        self,
        *,
        project_id: int,
        title: str,
        actor: AuthenticatedPrincipal,
        description: str = "",
        parent_id: int | None = None,
        milestone_id: int | None = None,
        priority: str = "medium",
        assignee_id: int | None = None,
        due_date: date | None = None,
        expected_hours: Decimal = Decimal("0.00"),
        is_group: bool = False,
    ) -> Task:
        await self.get_project(project_id, actor)
        if parent_id is not None:
            await self._get_group_parent(project_id, parent_id)
        if milestone_id is not None:
            ms = await self._milestones.get_by_id(milestone_id)
            if ms is None or ms.project_id != project_id:
                raise ValidationError(
                    f"Milestone {milestone_id} is not in project {project_id}.",
                    code="pms.invalid_milestone",
                )
        task = Task(
            project_id=project_id,
            parent_id=parent_id,
            milestone_id=milestone_id,
            is_group=is_group,
            title=title.strip(),
            description=description,
            priority=priority,
            assignee_id=assignee_id,
            due_date=due_date,
            expected_hours=expected_hours,
        )
        await self._tasks.add(task)
        await self._uow.commit()
        return task

    async def create_tree(
        self,
        *,
        project_id: int,
        nodes: list[TaskNodeInput],
        actor: AuthenticatedPrincipal,
        commit: bool = True,
    ) -> list[Task]:
        """Atomically create a hierarchical WBS tree (up to 200 nodes)."""
        await self.get_project(project_id, actor)
        total_nodes = self._count_nodes(nodes)
        if total_nodes > self.MAX_TREE_SIZE:
            raise TreeLimitExceededError(
                f"Task tree size ({total_nodes}) exceeds limit of {self.MAX_TREE_SIZE}."
            )
        created: list[Task] = []

        async def _walk(items: list[TaskNodeInput], parent_id: int | None) -> None:
            for idx, node in enumerate(items):
                t = Task(
                    project_id=project_id,
                    parent_id=parent_id,
                    is_group=bool(node.children),
                    title=node.title.strip(),
                    description=node.description,
                    priority=node.priority,
                    expected_hours=node.expected_hours,
                    order=idx,
                )
                await self._tasks.add(t)
                created.append(t)
                if node.children:
                    await _walk(node.children, t.id)

        await _walk(nodes, None)
        if commit:
            await self._uow.commit()
        return created

    async def update_task(
        self,
        task_id: int,
        *,
        actor: AuthenticatedPrincipal,
        status: str | None = None,
        priority: str | None = None,
        parent_id: int | None = None,
    ) -> Task:
        task = await self._get_task(task_id, actor)
        if parent_id is not None and not await self._tasks.check_no_cycle(task.id, parent_id):
            raise TaskCycleError("Cannot assign a descendant as task parent.")
        if parent_id is not None:
            await self._get_group_parent(task.project_id, parent_id)
            task.parent_id = parent_id
        if priority is not None:
            task.priority = priority
        if status is not None and status != task.status:
            task.status = status
            now = datetime.now(UTC)
            if status == "working" and task.started_at is None:
                task.started_at = now
            # Django Task.save(): completed_at only while done, cleared on reopen.
            task.completed_at = now if status == "done" else None
        await self._uow.commit()
        return task

    async def get_board(
        self, project_id: int, actor: AuthenticatedPrincipal
    ) -> dict[str, list[Task]]:
        await self.get_project(project_id, actor)
        all_tasks = await self._tasks.list_for_project(project_id)
        columns: dict[str, list[Task]] = {col: [] for col in self.BOARD_COLUMNS}
        for t in all_tasks:
            if not t.is_group:  # group rows are WBS headers, not cards
                columns.setdefault(t.status, []).append(t)
        return columns

    async def log_time(
        self,
        *,
        task_id: int,
        hours: Decimal,
        note: str,
        logged_date: date,
        actor: AuthenticatedPrincipal,
    ) -> TimeLog:
        task = await self._get_task(task_id, actor)
        entry = TimeLog(
            task_id=task_id, user_id=actor.user_id, hours=hours, note=note, logged_date=logged_date
        )
        self._uow.session.add(entry)
        await self._uow.session.flush()
        task.actual_hours = await self._tasks.sum_logged_hours(task_id)
        await self._uow.commit()
        return entry

    async def list_tasks(self, project_id: int, actor: AuthenticatedPrincipal) -> list[Task]:
        await self.get_project(project_id, actor)
        return list(await self._tasks.list_for_project(project_id))

    async def list_milestones(
        self, project_id: int, actor: AuthenticatedPrincipal
    ) -> list[Milestone]:
        await self.get_project(project_id, actor)
        return list(await self._milestones.list_for_project(project_id))

    @classmethod
    def _count_nodes(cls, nodes: list[Any]) -> int:
        return sum(1 + cls._count_nodes(n.children) for n in nodes)
