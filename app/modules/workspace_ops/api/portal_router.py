"""Portal overview and Cmd+K federated search router."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.core.cache import cache_get_or_set_json
from app.core.dependencies import CacheDep
from app.modules.auth_identity.dependencies import CurrentPrincipalDep
from app.modules.workspace_ops.api.schemas import PortalOverviewRead, SearchHitRead
from app.modules.workspace_ops.dependencies import (
    FollowUpServiceDep,
    NotificationServiceDep,
    PortalServiceDep,
    SearchServiceDep,
)
from app.shared.schemas import PageParams

router = APIRouter(tags=["Portal & Workspace Ops"])


@router.get("/portal", response_model=PortalOverviewRead, summary="Workspace hub overview")
async def portal_overview(
    principal: CurrentPrincipalDep,
    portal: PortalServiceDep,
    notifications: NotificationServiceDep,
    followups: FollowUpServiceDep,
    cache: CacheDep,
) -> PortalOverviewRead:
    async def _load() -> dict[str, object]:
        unread = await notifications.unread_count(principal.user_id)
        pending = await followups.list_follow_ups(
            actor=principal,
            assigned_to_id=principal.user_id,
            status="pending",
            params=PageParams(page=1, page_size=1),
        )
        modules = await portal.get_overview(principal)
        return PortalOverviewRead(
            unread_notifications=unread,
            pending_followups=pending.total,
            modules=modules,
        ).model_dump(mode="json")

    payload = await cache_get_or_set_json(
        cache,
        "portal",
        f"u{principal.user_id}",
        _load,
        ttl_seconds=15,
    )
    return PortalOverviewRead.model_validate(payload)


@router.get("/search", response_model=list[SearchHitRead], summary="Global Cmd+K federated search")
async def quick_search(
    q: Annotated[str, Query(max_length=200)],
    principal: CurrentPrincipalDep,
    search: SearchServiceDep,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> list[SearchHitRead]:
    hits = await search.search(q, principal, limit_per_module=limit)
    return [
        SearchHitRead(
            module=h.module,
            entity_type=h.entity_type,
            entity_id=h.entity_id,
            title=h.title,
            subtitle=h.subtitle,
            url=h.url,
        )
        for h in hits
    ]
