"""REST router for PMS Projects, WBS Trees, Kanban Board, Milestones, and TimeLogs."""

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.pms.api.schemas import (
    MilestoneCreate,
    MilestoneRead,
    ProjectCreate,
    ProjectRead,
    TaskCreate,
    TaskRead,
    TaskTreeNodeSchema,
    TaskUpdate,
    TimeLogCreate,
    TimeLogRead,
)
from app.modules.pms.dependencies import ProjectServiceDep
from app.modules.pms.services.pms_service import TaskNodeInput
from app.shared.schemas import Page, PageParams

router = APIRouter(prefix="/pms", tags=["PMS"])


def _to_node_input(node: TaskTreeNodeSchema) -> TaskNodeInput:
    return TaskNodeInput(
        title=node.title,
        description=node.description,
        priority=node.priority,
        expected_hours=node.expected_hours,
        children=[_to_node_input(ch) for ch in node.children],
    )


@router.get("/projects", response_model=Page[ProjectRead])
async def list_projects(
    principal: CurrentPrincipalDep,
    pms: ProjectServiceDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[ProjectRead]:
    res = await pms.list_projects(
        actor=principal, params=PageParams(page=page, page_size=page_size)
    )
    return Page(
        items=[ProjectRead.model_validate(p) for p in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post("/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    principal: StaffPrincipalDep,
    pms: ProjectServiceDep,
    cache: CacheDep,
) -> ProjectRead:
    proj = await pms.create_project(
        name=payload.name,
        description=payload.description,
        health=payload.health,
        customer_id=payload.customer_id,
        opportunity_id=payload.opportunity_id,
        budget=payload.budget,
        start_date=payload.start_date,
        due_date=payload.due_date,
        owner_id=principal.user_id,
    )
    await safe_bump_namespace_version(cache, "portal")
    return ProjectRead.model_validate(proj)


@router.get("/projects/{project_id}/board")
async def get_kanban_board(
    project_id: int, principal: CurrentPrincipalDep, pms: ProjectServiceDep
) -> dict[str, list[TaskRead]]:
    cols = await pms.get_board(project_id, principal)
    return {k: [TaskRead.model_validate(t) for t in tasks] for k, tasks in cols.items()}


@router.get("/projects/{project_id}/tasks", response_model=list[TaskRead])
async def list_tasks(
    project_id: int, principal: CurrentPrincipalDep, pms: ProjectServiceDep
) -> list[TaskRead]:
    return [TaskRead.model_validate(t) for t in await pms.list_tasks(project_id, principal)]


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_task(
    project_id: int, payload: TaskCreate, principal: StaffPrincipalDep, pms: ProjectServiceDep
) -> TaskRead:
    task = await pms.create_task(
        project_id=project_id,
        actor=principal,
        title=payload.title,
        description=payload.description,
        parent_id=payload.parent_id,
        milestone_id=payload.milestone_id,
        priority=payload.priority,
        due_date=payload.due_date,
        expected_hours=payload.expected_hours,
    )
    return TaskRead.model_validate(task)


@router.post(
    "/projects/{project_id}/tasks/tree",
    response_model=list[TaskRead],
    status_code=status.HTTP_201_CREATED,
)
async def create_task_tree(
    project_id: int,
    nodes: list[TaskTreeNodeSchema],
    principal: StaffPrincipalDep,
    pms: ProjectServiceDep,
) -> list[TaskRead]:
    created = await pms.create_tree(
        project_id=project_id, nodes=[_to_node_input(n) for n in nodes], actor=principal
    )
    return [TaskRead.model_validate(t) for t in created]


@router.patch("/tasks/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: int, payload: TaskUpdate, principal: StaffPrincipalDep, pms: ProjectServiceDep
) -> TaskRead:
    updated = await pms.update_task(
        task_id,
        actor=principal,
        status=payload.status,
        priority=payload.priority,
        parent_id=payload.parent_id,
    )
    return TaskRead.model_validate(updated)


@router.post(
    "/projects/{project_id}/milestones",
    response_model=MilestoneRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_milestone(
    project_id: int, payload: MilestoneCreate, principal: StaffPrincipalDep, pms: ProjectServiceDep
) -> MilestoneRead:
    ms = await pms.add_milestone(
        project_id=project_id, title=payload.title, due_date=payload.due_date, actor=principal
    )
    return MilestoneRead.model_validate(ms)


@router.get("/projects/{project_id}/milestones", response_model=list[MilestoneRead])
async def list_milestones(
    project_id: int, principal: CurrentPrincipalDep, pms: ProjectServiceDep
) -> list[MilestoneRead]:
    return [
        MilestoneRead.model_validate(m) for m in await pms.list_milestones(project_id, principal)
    ]


@router.post(
    "/tasks/{task_id}/time-logs",
    response_model=TimeLogRead,
    status_code=status.HTTP_201_CREATED,
)
async def log_task_time(
    task_id: int,
    payload: TimeLogCreate,
    principal: StaffPrincipalDep,
    pms: ProjectServiceDep,
) -> TimeLogRead:
    entry = await pms.log_time(
        task_id=task_id,
        hours=payload.hours,
        note=payload.note,
        logged_date=payload.logged_date,
        actor=principal,
    )
    return TimeLogRead.model_validate(entry)
