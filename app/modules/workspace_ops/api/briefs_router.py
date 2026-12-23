"""Operational briefs router."""

from typing import Annotated

from fastapi import APIRouter, Query, status
from fastapi.responses import StreamingResponse

from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.workspace_ops.api.schemas import (
    BriefCreateRequest,
    BriefRead,
    BriefUpdateRequest,
)
from app.modules.workspace_ops.dependencies import BriefServiceDep
from app.shared.csv_export import csv_streaming_response
from app.shared.schemas import Page, PageParams

router = APIRouter(prefix="/briefs", tags=["Portal & Workspace Ops"])


@router.get("", response_model=Page[BriefRead], summary="List workspace briefs")
async def list_briefs(
    _principal: CurrentPrincipalDep,
    service: BriefServiceDep,
    status_filter: str | None = None,
    target_type: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[BriefRead]:
    result = await service.list_briefs(
        status=status_filter,
        target_type=target_type,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[BriefRead.model_validate(b) for b in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.post(
    "/generate",
    response_model=BriefRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate an operational brief",
)
async def generate_brief(
    payload: BriefCreateRequest,
    principal: StaffPrincipalDep,
    service: BriefServiceDep,
) -> BriefRead:
    created = await service.generate_brief(
        title=payload.title,
        target_type=payload.target_type,
        target_id=payload.target_id,
        app_scope=payload.app_scope,
        source="manual",
        summary=payload.summary,
        key_points=payload.key_points,
        for_user_id=principal.user_id,
        created_by_id=principal.user_id,
    )
    return BriefRead.model_validate(created)


@router.get("/export.csv", summary="Export briefs CSV")
async def export_briefs_csv(
    _principal: CurrentPrincipalDep, service: BriefServiceDep
) -> StreamingResponse:
    items = []
    page = 1
    while True:  # page through everything; a silently cut-off export looks complete
        result = await service.list_briefs(params=PageParams(page=page, page_size=100))
        items.extend(result.items)
        if page >= result.total_pages:
            break
        page += 1
    rows = [
        [b.id, b.title, b.target_type, b.target_id, b.status, b.brief_date, b.summary]
        for b in items
    ]
    return csv_streaming_response(
        filename="briefs.csv",
        headers=["ID", "Title", "Target Type", "Target ID", "Status", "Date", "Summary"],
        rows=rows,
    )


@router.get("/{brief_id}", response_model=BriefRead, summary="Get brief detail")
async def get_brief(
    brief_id: int, _principal: CurrentPrincipalDep, service: BriefServiceDep
) -> BriefRead:
    return BriefRead.model_validate(await service.get_brief(brief_id))


@router.patch("/{brief_id}", response_model=BriefRead, summary="Update brief")
async def update_brief(
    brief_id: int,
    payload: BriefUpdateRequest,
    _principal: StaffPrincipalDep,
    service: BriefServiceDep,
) -> BriefRead:
    updated = await service.update_brief(
        brief_id, status=payload.status, is_pinned=payload.is_pinned, notes=payload.notes
    )
    return BriefRead.model_validate(updated)
