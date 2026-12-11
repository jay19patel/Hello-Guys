"""FastAPI Depends() wiring for PMS."""

from typing import Annotated

from fastapi import Depends

from app.core.dependencies import UnitOfWorkDep
from app.modules.pms.repositories.pms_repository import (
    MilestoneRepository,
    ProjectRepository,
    TaskRepository,
)
from app.modules.pms.services.pms_service import ProjectService


def get_project_service(uow: UnitOfWorkDep) -> ProjectService:
    return ProjectService(
        uow=uow,
        projects=ProjectRepository(uow.session),
        tasks=TaskRepository(uow.session),
        milestones=MilestoneRepository(uow.session),
    )


ProjectServiceDep = Annotated[ProjectService, Depends(get_project_service)]
