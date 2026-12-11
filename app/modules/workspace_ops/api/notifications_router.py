"""Notifications REST and SSE push router."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from sse_starlette.sse import EventSourceResponse

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep, RealtimeHubDep, UnitOfWorkDep
from app.modules.auth_identity.dependencies import CurrentPrincipalDep
from app.modules.workspace_ops.api.schemas import (
    MarkReadRequest,
    NotificationRead,
    UnreadCountRead,
)
from app.modules.workspace_ops.dependencies import NotificationServiceDep
from app.shared.csv_export import csv_streaming_response
from app.shared.schemas import AckResponse, Page, PageParams

router = APIRouter(prefix="/notifications", tags=["Portal & Workspace Ops"])


@router.get("", response_model=Page[NotificationRead], summary="List user notifications")
async def list_notifications(
    principal: CurrentPrincipalDep,
    service: NotificationServiceDep,
    unread_only: bool = False,
    category: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Page[NotificationRead]:
    result = await service.list_inbox(
        principal.user_id,
        unread_only=unread_only,
        category=category,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[NotificationRead.model_validate(i) for i in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/unread-count", response_model=UnreadCountRead, summary="Get unread count")
async def unread_count(
    principal: CurrentPrincipalDep, service: NotificationServiceDep
) -> UnreadCountRead:
    return UnreadCountRead(unread_count=await service.unread_count(principal.user_id))


@router.post("/read", response_model=AckResponse, summary="Mark notifications as read")
async def mark_read(
    payload: MarkReadRequest,
    principal: CurrentPrincipalDep,
    service: NotificationServiceDep,
    cache: CacheDep,
) -> AckResponse:
    updated = await service.mark_read(principal.user_id, ids=payload.ids)
    await safe_bump_namespace_version(cache, "portal")
    return AckResponse(message=f"Marked {updated} notifications as read.")


@router.get("/export.csv", summary="Export notifications CSV")
async def export_notifications_csv(
    principal: CurrentPrincipalDep, service: NotificationServiceDep
) -> StreamingResponse:
    result = await service.list_inbox(principal.user_id, params=PageParams(page=1, page_size=100))
    rows = [
        [n.id, n.category, n.level, n.title, n.body, n.is_read, n.created_at.isoformat()]
        for n in result.items
    ]
    return csv_streaming_response(
        filename="notifications.csv",
        headers=["ID", "Category", "Level", "Title", "Body", "Is Read", "Created At"],
        rows=rows,
    )


@router.get("/stream", summary="Live SSE stream of incoming user notifications")
async def stream_notifications(
    principal: CurrentPrincipalDep,
    hub: RealtimeHubDep,
    uow: UnitOfWorkDep,
) -> EventSourceResponse:
    # Close DB session before holding the SSE stream open.
    await uow.__aexit__(None, None, None)

    async def _event_generator() -> AsyncIterator[dict[str, str]]:
        async for ev in hub.subscribe(f"notifications:{principal.user_id}"):
            yield {"event": ev.event_type, "data": ev.to_json()}

    return EventSourceResponse(_event_generator())
