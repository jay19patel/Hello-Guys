"""Admin audit logs, schedulers, and background job telemetry router."""

from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import StreamingResponse

from app.modules.auth_identity.dependencies import AdminPrincipalDep
from app.modules.workspace_ops.api.schemas import (
    AuditLogRead,
    JobRunLogRead,
    JobStatsRead,
    SchedulerTaskRead,
    TriggerJobRequest,
)
from app.modules.workspace_ops.dependencies import AuditJobServiceDep
from app.shared.csv_export import csv_streaming_response
from app.shared.schemas import AckResponse, Page, PageParams

router = APIRouter(prefix="/ops", tags=["Portal & Workspace Ops"])


@router.get("/audit", response_model=Page[AuditLogRead], summary="List audit logs (Admin)")
async def list_audit_logs(
    _admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
    app_name: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Page[AuditLogRead]:
    result = await service.list_audits(
        app_name=app_name, params=PageParams(page=page, page_size=page_size)
    )
    return Page(
        items=[AuditLogRead.model_validate(a) for a in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/audit/export.csv", summary="Export audit logs CSV (Admin)")
async def export_audit_csv(
    _admin: AdminPrincipalDep, service: AuditJobServiceDep
) -> StreamingResponse:
    items = []
    page = 1
    while True:  # page through everything; a silently cut-off export looks complete
        result = await service.list_audits(params=PageParams(page=page, page_size=100))
        items.extend(result.items)
        if page >= result.total_pages:
            break
        page += 1
    rows = [
        [a.id, a.actor_id, a.app, a.action, a.target_label, a.ip_address, a.created_at.isoformat()]
        for a in items
    ]
    return csv_streaming_response(
        filename="audit_logs.csv",
        headers=["ID", "Actor ID", "App", "Action", "Target", "IP", "Created At"],
        rows=rows,
    )


@router.get("/jobs", response_model=Page[JobRunLogRead], summary="List background job logs (Admin)")
async def list_jobs(
    _admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
    status_filter: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Page[JobRunLogRead]:
    result = await service.list_jobs(
        status=status_filter, params=PageParams(page=page, page_size=page_size)
    )
    return Page(
        items=[JobRunLogRead.model_validate(j) for j in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/jobs/stats", response_model=JobStatsRead, summary="Background worker & job KPIs")
async def job_stats(
    request: Request,
    _admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
) -> JobStatsRead:
    data = await service.get_job_stats(redis_client=getattr(request.app.state, "redis", None))
    return JobStatsRead(**data)


@router.post(
    "/jobs/trigger",
    response_model=JobRunLogRead,
    status_code=status.HTTP_201_CREATED,
    summary="Execute a background task now and record telemetry (Admin)",
)
async def trigger_job(
    request: Request,
    payload: TriggerJobRequest,
    admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
) -> JobRunLogRead:
    saved = await service.trigger_job(
        job_name=payload.job_name,
        actor_id=admin.user_id,
        session_factory=request.app.state.session_factory,
        realtime=request.app.state.realtime_hub,
    )
    return JobRunLogRead.model_validate(saved)


@router.get(
    "/schedulers",
    response_model=list[SchedulerTaskRead],
    summary="List scheduled cron tasks and latest run state (Admin)",
)
async def list_schedulers(
    _admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
) -> list[SchedulerTaskRead]:
    items = await service.list_schedulers()
    return [SchedulerTaskRead(**item) for item in items]


@router.post("/jobs/prune", response_model=AckResponse, summary="Prune old job logs (Admin)")
async def prune_jobs(
    _admin: AdminPrincipalDep,
    service: AuditJobServiceDep,
    days: Annotated[int, Query(ge=1, le=3650)] = 30,
) -> AckResponse:
    deleted = await service.prune_job_logs(days=days)
    return AckResponse(message=f"Pruned {deleted} old job logs.")
