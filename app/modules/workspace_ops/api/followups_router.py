"""Follow-ups and quick-add TODO router."""

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.core.cache import safe_bump_namespace_version
from app.core.dependencies import CacheDep
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.workspace_ops.api.schemas import (
    FollowUpActionRequest,
    FollowUpChannelCreate,
    FollowUpChannelRead,
    FollowUpCreate,
    FollowUpRead,
    FollowUpStatsRead,
    FollowUpUpdate,
    QuickTodoRequest,
)
from app.modules.workspace_ops.dependencies import AuditJobServiceDep, FollowUpServiceDep
from app.shared.schemas import Page, PageParams

router = APIRouter(prefix="/follow-ups", tags=["Portal & Workspace Ops"])

PageQ = Annotated[int, Query(ge=1)]
PageSizeQ = Annotated[int, Query(ge=1, le=100)]


@router.get("/stats", response_model=FollowUpStatsRead, summary="Follow-up KPI summary")
async def followup_stats(
    principal: CurrentPrincipalDep,
    service: FollowUpServiceDep,
    mine_only: bool = True,
) -> FollowUpStatsRead:
    assignee = principal.user_id if mine_only else None
    stats = await service.get_stats(actor=principal, assigned_to_id=assignee)
    return FollowUpStatsRead(**stats)  # type: ignore[arg-type]


@router.get("", response_model=Page[FollowUpRead], summary="List follow-ups")
async def list_followups(
    principal: CurrentPrincipalDep,
    service: FollowUpServiceDep,
    mine_only: bool = True,
    status_filter: str | None = None,
    priority: str | None = None,
    channel_id: int | None = None,
    q: str | None = None,
    page: PageQ = 1,
    page_size: PageSizeQ = 20,
) -> Page[FollowUpRead]:
    # mine_only=false widens to everything the caller may see (Admins: all; others: own).
    assignee = principal.user_id if mine_only else None
    result = await service.list_follow_ups(
        actor=principal,
        assigned_to_id=assignee,
        status=status_filter,
        priority=priority,
        channel_id=channel_id,
        query=q,
        params=PageParams(page=page, page_size=page_size),
    )
    return Page(
        items=[FollowUpRead.model_validate(i) for i in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.post(
    "",
    response_model=FollowUpRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create structured follow-up",
)
async def create_followup(
    payload: FollowUpCreate,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
    cache: CacheDep,
) -> FollowUpRead:
    created = await service.create_follow_up(
        title=payload.title,
        note=payload.note,
        kind=payload.kind,
        priority=payload.priority,
        due_at=payload.due_at,
        recurrence=payload.recurrence,
        remind_before_minutes=payload.remind_before_minutes,
        channel_id=payload.channel_id,
        assigned_to_id=payload.assigned_to_id or principal.user_id,
        created_by_id=principal.user_id,
        related_label=payload.related_label,
        related_url=payload.related_url,
        entity_type=payload.entity_type,
        entity_id=payload.entity_id,
    )
    await safe_bump_namespace_version(cache, "portal")
    return FollowUpRead.model_validate(created)


@router.post(
    "/quick-add",
    response_model=FollowUpRead,
    status_code=status.HTTP_201_CREATED,
    summary="Parse free-form English/Hinglish text into a follow-up",
)
async def quick_add_followup(
    payload: QuickTodoRequest,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
    cache: CacheDep,
) -> FollowUpRead:
    created = await service.quick_add(text=payload.text, actor=principal)
    await safe_bump_namespace_version(cache, "portal")
    return FollowUpRead.model_validate(created)


@router.get("/channels", response_model=list[FollowUpChannelRead], summary="List channels")
async def list_channels(
    _principal: CurrentPrincipalDep,
    service: FollowUpServiceDep,
    include_inactive: bool = False,
) -> list[FollowUpChannelRead]:
    channels = await service.list_channels(include_inactive=include_inactive)
    return [FollowUpChannelRead.model_validate(c) for c in channels]


@router.post(
    "/channels",
    response_model=FollowUpChannelRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create (or re-activate) a follow-up channel",
)
async def create_channel(
    payload: FollowUpChannelCreate,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
) -> FollowUpChannelRead:
    channel = await service.create_channel(
        name=payload.name, icon=payload.icon, color=payload.color, actor=principal
    )
    return FollowUpChannelRead.model_validate(channel)


@router.post(
    "/channels/{channel_id}/toggle",
    response_model=FollowUpChannelRead,
    summary="Activate/deactivate a channel",
)
async def toggle_channel(
    channel_id: int, _principal: StaffPrincipalDep, service: FollowUpServiceDep
) -> FollowUpChannelRead:
    return FollowUpChannelRead.model_validate(await service.toggle_channel(channel_id))


@router.post("/{followup_id}/action", response_model=FollowUpRead, summary="Done/snooze/cancel")
async def act_on_followup(
    followup_id: int,
    payload: FollowUpActionRequest,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
    cache: CacheDep,
) -> FollowUpRead:
    updated = await service.apply_action(
        followup_id=followup_id,
        action=payload.action,
        actor=principal,
        snooze_minutes=payload.snooze_minutes,
        due_at=payload.due_at,
    )
    await safe_bump_namespace_version(cache, "portal")
    return FollowUpRead.model_validate(updated)


@router.patch("/{followup_id}", response_model=FollowUpRead, summary="Edit a follow-up")
async def update_followup(
    followup_id: int,
    payload: FollowUpUpdate,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
    cache: CacheDep,
) -> FollowUpRead:
    updated = await service.update_follow_up(
        followup_id, actor=principal, changes=payload.model_dump(exclude_unset=True)
    )
    await safe_bump_namespace_version(cache, "portal")
    return FollowUpRead.model_validate(updated)


@router.delete(
    "/{followup_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a follow-up"
)
async def delete_followup(
    followup_id: int,
    principal: StaffPrincipalDep,
    service: FollowUpServiceDep,
    audit: AuditJobServiceDep,
    cache: CacheDep,
) -> Response:
    deleted = await service.delete_follow_up(followup_id, actor=principal)
    await audit.log_action(
        actor_id=principal.user_id, app="core", action="followup.delete", target_label=deleted.title
    )
    await safe_bump_namespace_version(cache, "portal")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
