"""PMS Project, WBS TaskTree, Milestone, Kanban Board, and TimeLog services."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select

from app.core.base_service import BaseService
from app.core.exceptions import ValidationError
from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.crm.models.crm_models import Customer, Opportunity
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
from app.modules.workspace_ops.services.followup_service import local_tz
from app.shared.schemas import Page, PageParams


def derive_health(
    *, manual: str, project_due: date | None, total: int, done: int, overdue: int, today: date
) -> str:
    """Health from task state, so a project cannot stay "on track" while everything slips.

    A project with no tasks keeps whatever health was set by hand."""
    if (total and done == total) or (manual == "completed" and done == total):
        return "completed"
    if project_due is not None and project_due < today:
        return "delayed"
    open_tasks = total - done
    if overdue and overdue * 3 >= open_tasks:
        return "delayed"
    if overdue:
        return "at_risk"
    return "on_track" if total else manual


@dataclass(slots=True)
class TaskNodeInput:
    title: str
    description: str = ""
    priority: str = "medium"
    expected_hours: Decimal = Decimal("0.00")
    children: list["TaskNodeInput"] = field(default_factory=list)


@dataclass(slots=True)
class TaskNode:
    """A task in the tree. `total` and `done` count the real (leaf) tasks at or below it."""

    task: Task
    children: list["TaskNode"] = field(default_factory=list)
    total: int = 0
    done: int = 0


@dataclass(slots=True)
class MilestoneBranch:
    milestone: Milestone | None  # None = tasks without a milestone
    nodes: list[TaskNode]

    @property
    def total(self) -> int:
        return sum(n.total for n in self.nodes)

    @property
    def done(self) -> int:
        return sum(n.done for n in self.nodes)


def _with_descendants(task_id: int, tasks: Sequence[Task]) -> list[Task]:
    keep = {task_id}
    while found := {t.id for t in tasks if t.parent_id in keep} - keep:
        keep |= found
    return [t for t in tasks if t.id in keep]


def build_task_tree(
    tasks: Sequence[Task], milestones: Sequence[Milestone]
) -> list[MilestoneBranch]:
    """Milestone -> task -> subtask, in display order."""
    nodes = {t.id: TaskNode(t) for t in tasks}
    roots: list[TaskNode] = []
    for t in tasks:
        parent = nodes.get(t.parent_id) if t.parent_id is not None else None
        (parent.children if parent else roots).append(nodes[t.id])

    def count(node: TaskNode) -> None:
        for child in node.children:
            count(child)
        if node.task.is_group:
            node.total = sum(c.total for c in node.children)
            node.done = sum(c.done for c in node.children)
        elif node.task.status != "cancelled":
            node.total, node.done = 1, int(node.task.status == "done")

    for root in roots:
        count(root)
    branches = [
        MilestoneBranch(ms, [n for n in roots if n.task.milestone_id == ms.id])
        for ms in milestones
    ]
    known = {ms.id for ms in milestones}
    loose = [n for n in roots if n.task.milestone_id not in known]
    return [*branches, MilestoneBranch(None, loose)] if loose or not branches else branches


@dataclass(slots=True)
class Tracking:
    """Where a set of tasks stands today. Headings and cancelled tasks are not counted."""

    by_status: dict[str, int]
    late: list[Task]
    due_soon: list[Task]  # next 7 days
    done_this_week: int
    hours_expected: Decimal
    hours_spent: Decimal
    people: list[tuple[int | None, int, int]]  # (user id or None, open, late), busiest first

    @property
    def total(self) -> int:
        return sum(self.by_status.values())

    @property
    def done(self) -> int:
        return self.by_status["done"]

    @property
    def left(self) -> int:
        return self.total - self.done

    @property
    def pct(self) -> int:
        return round(self.done / self.total * 100) if self.total else 0


def track(tasks: Sequence[Task], today: date) -> Tracking:
    real = [t for t in tasks if not t.is_group and t.status != "cancelled"]
    open_tasks = sorted(
        (t for t in real if t.status != "done"), key=lambda t: (t.due_date or date.max, t.id)
    )
    late = [t for t in open_tasks if t.due_date and t.due_date < today]
    week_ago = datetime.now(UTC) - timedelta(days=7)
    open_by = Counter(t.assignee_id for t in open_tasks)
    late_by = Counter(t.assignee_id for t in late)
    return Tracking(
        by_status={
            k: sum(t.status == k for t in real) for k in ("done", "review", "working", "open")
        },
        late=late,
        due_soon=[
            t
            for t in open_tasks
            if t.due_date and today <= t.due_date <= today + timedelta(days=7)
        ],
        done_this_week=sum(
            t.status == "done"
            and t.completed_at is not None
            and t.completed_at.replace(tzinfo=t.completed_at.tzinfo or UTC) >= week_ago
            for t in real
        ),
        hours_expected=sum((t.expected_hours for t in real), Decimal(0)),
        # Time logged on a task before it was split into subtasks still counts.
        hours_spent=sum((t.actual_hours for t in tasks), Decimal(0)),
        people=[(uid, n, late_by[uid]) for uid, n in open_by.most_common()],
    )


def time_used_pct(project: Project, today: date) -> int | None:
    """How much of the planned time has passed; None without a deadline."""
    if project.due_date is None:
        return None
    start = project.start_date or project.created_at.date()
    days = (project.due_date - start).days
    if days <= 0:
        return 100 if today >= project.due_date else 0
    return max(0, min(100, round((today - start).days / days * 100)))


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
        if start_date and due_date and due_date < start_date:
            raise ValidationError("Due date cannot be before start date.", code="pms.invalid_dates")
        for model, ref_id, label in (
            (Customer, customer_id, "Customer"),
            (Opportunity, opportunity_id, "Opportunity"),
        ):
            if ref_id is not None and await self._uow.session.get(model, ref_id) is None:
                raise ValidationError(f"{label} {ref_id} does not exist.", code="pms.invalid_link")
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
        await self._apply_health(list(items))
        return self.paginate(list(items), total, params)

    async def all_work(self, project_ids: list[int]) -> tuple[list[Task], list[Milestone]]:
        """Tasks and milestones of several projects (pass only ids the person may see)."""
        # shortcut: loads every task to count in Python; move to SQL past ~10,000 tasks.
        return (
            list(await self._tasks.list_for_projects(project_ids)),
            list(await self._milestones.list_for_projects(project_ids)),
        )

    async def get_project(self, project_id: int, actor: AuthenticatedPrincipal) -> Project:
        """Admins see every project; others only projects they own or are members of."""
        project = await self._projects.get_by_id(project_id)
        if project is None or (
            actor.role != UserRole.ADMIN
            and not await self._projects.is_visible_to(project, actor.user_id)
        ):
            raise ProjectNotFoundError(f"Project {project_id} not found.")
        await self._apply_health([project])
        return project

    async def _apply_health(self, projects: list[Project]) -> None:
        today = datetime.now(local_tz()).date()
        counts = await self._tasks.health_counts([p.id for p in projects], today)
        for p in projects:
            total, done, overdue = counts.get(p.id, (0, 0, 0))
            p.health = derive_health(
                manual=p.health,
                project_due=p.due_date,
                total=total,
                done=done,
                overdue=overdue,
                today=today,
            )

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
        await self._check_milestone(project_id, milestone_id)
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
        await self._uow.session.flush()
        project = await self._projects.get_by_id(task.project_id)
        if project is not None:
            await self._apply_health([project])
        await self._uow.commit()
        return task

    async def get_task(self, task_id: int, actor: AuthenticatedPrincipal) -> tuple[Task, Project]:
        """A task and its project, if the actor may see that project."""
        task = await self._get_task(task_id, actor)
        return task, await self.get_project(task.project_id, actor)

    async def edit_task(
        self,
        task_id: int,
        *,
        actor: AuthenticatedPrincipal,
        title: str,
        description: str,
        priority: str,
        due_date: date | None,
        expected_hours: Decimal,
        milestone_id: int | None,
        assignee_id: int | None,
    ) -> Task:
        """Save the task page's form; subtasks follow the task into its milestone."""
        task = await self._get_task(task_id, actor)
        await self._check_milestone(task.project_id, milestone_id)
        if assignee_id is not None and assignee_id != task.assignee_id:
            await self._add_member(task.project_id, assignee_id)
        task.title = title.strip()
        task.description = description.strip()
        task.priority = priority
        task.due_date = due_date
        task.expected_hours = expected_hours
        task.assignee_id = assignee_id
        if task.parent_id is None and milestone_id != task.milestone_id:
            tasks = await self._tasks.list_for_project(task.project_id)
            for t in _with_descendants(task.id, tasks):
                t.milestone_id = milestone_id
        await self._uow.commit()
        return task

    async def add_subtask(
        self, parent_id: int, *, actor: AuthenticatedPrincipal, title: str, due_date: date | None
    ) -> Task:
        """Break a task into parts. The parent becomes a heading whose progress is its parts'."""
        parent = await self._get_task(parent_id, actor)
        parent.is_group = True
        child = Task(
            project_id=parent.project_id,
            parent_id=parent.id,
            milestone_id=parent.milestone_id,
            title=title.strip(),
            due_date=due_date,
            assignee_id=parent.assignee_id,
        )
        await self._tasks.add(child)
        await self._uow.commit()
        return child

    async def _get_milestone(self, milestone_id: int, actor: AuthenticatedPrincipal) -> Milestone:
        ms = await self._milestones.get_by_id(milestone_id)
        if ms is None:
            raise ProjectNotFoundError(f"Milestone {milestone_id} not found.")
        await self.get_project(ms.project_id, actor)
        return ms

    async def set_milestone_done(
        self, milestone_id: int, *, done: bool, actor: AuthenticatedPrincipal
    ) -> Milestone:
        ms = await self._get_milestone(milestone_id, actor)
        ms.done = done
        await self._uow.commit()
        return ms

    async def edit_milestone(
        self, milestone_id: int, *, title: str, due_date: date | None, actor: AuthenticatedPrincipal
    ) -> Milestone:
        ms = await self._get_milestone(milestone_id, actor)
        ms.title, ms.due_date = title.strip(), due_date
        await self._uow.commit()
        return ms

    async def delete_milestone(self, milestone_id: int, *, actor: AuthenticatedPrincipal) -> int:
        """Remove a milestone; its tasks stay, without a milestone. Returns the project id."""
        ms = await self._get_milestone(milestone_id, actor)
        project_id = ms.project_id
        await self._uow.session.delete(ms)
        await self._uow.commit()
        return project_id

    async def edit_project(
        self,
        project_id: int,
        *,
        actor: AuthenticatedPrincipal,
        name: str,
        description: str,
        status: str,
        budget: Decimal,
        customer_id: int | None,
        start_date: date | None,
        due_date: date | None,
    ) -> None:
        project = await self.get_project(project_id, actor)
        if start_date and due_date and due_date < start_date:
            raise ValidationError("Due date cannot be before start date.", code="pms.invalid_dates")
        if project.opportunity_id is None:  # with a deal, the deal decides the customer
            customer = (
                await self._uow.session.get(Customer, customer_id) if customer_id else None
            )
            if customer_id and customer is None:
                raise ValidationError("Choose a customer.", code="pms.invalid_link")
            project.customer_id = customer_id
        project.name = name.strip()
        project.description = description.strip()
        project.status = status
        project.budget = budget
        project.start_date = start_date
        project.due_date = due_date
        await self._uow.commit()

    async def member_ids(self, project_id: int) -> list[int]:
        stmt = select(ProjectMember.user_id).where(ProjectMember.project_id == project_id)
        return list((await self._uow.session.execute(stmt)).scalars())

    async def set_member(
        self, project_id: int, user_id: int, *, member: bool, actor: AuthenticatedPrincipal
    ) -> None:
        project = await self.get_project(project_id, actor)
        if member:
            await self._add_member(project_id, user_id)
        elif user_id == project.owner_id:
            raise ValidationError("The project owner cannot be removed.", code="pms.owner")
        else:
            await self._uow.session.execute(
                delete(ProjectMember).where(
                    ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
                )
            )
        await self._uow.commit()

    async def time_logs(self, task_id: int) -> list[TimeLog]:
        stmt = (
            select(TimeLog)
            .where(TimeLog.task_id == task_id)
            .order_by(TimeLog.logged_date.desc(), TimeLog.id.desc())
            .limit(50)
        )
        return list((await self._uow.session.execute(stmt)).scalars())

    async def people(self) -> dict[int, str]:
        """Active team members who can be given a task."""
        stmt = select(User).where(User.is_active.is_(True), User.is_system_bot.is_(False))
        users = (await self._uow.session.execute(stmt.order_by(User.full_name))).scalars()
        return {u.id: u.full_name or u.username for u in users}

    async def _add_member(self, project_id: int, user_id: int) -> None:
        """Whoever gets a task must be able to open its project."""
        if user_id not in await self.people():
            raise ValidationError("Choose someone from the team.", code="pms.invalid_assignee")
        project = await self._projects.get_by_id(project_id)
        if project is not None and not await self._projects.is_visible_to(project, user_id):
            self._uow.session.add(ProjectMember(project_id=project_id, user_id=user_id))

    async def _check_milestone(self, project_id: int, milestone_id: int | None) -> None:
        if milestone_id is None:
            return
        ms = await self._milestones.get_by_id(milestone_id)
        if ms is None or ms.project_id != project_id:
            raise ValidationError(
                f"Milestone {milestone_id} is not in project {project_id}.",
                code="pms.invalid_milestone",
            )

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
