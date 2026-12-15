"""REST router for omnichannel accounts, contacts, messages, Auto-DM, and AI approvals."""

from typing import Any

from fastapi import APIRouter, status

from app.modules.auth_identity.dependencies import (
    AdminPrincipalDep,
    CurrentPrincipalDep,
    StaffPrincipalDep,
)
from app.modules.channels.api.schemas import (
    ApprovalDecisionRequest,
    AutoReplyRuleCreate,
    AutoReplyRuleRead,
    ChannelAccountCreate,
    ChannelAccountDeleteResponse,
    ChannelAccountDetailRead,
    ChannelAccountRead,
    ChannelAccountStatsRead,
    ChannelAccountUpdate,
    ChannelContactRead,
    ChannelGlobalConfigRead,
    ChannelGlobalConfigUpdate,
    ChannelMessageRead,
    ChannelSendRequest,
    InstagramAccountSnapshotRead,
    PendingAIReplyRead,
    TokenVerifyResponse,
)
from app.modules.channels.dependencies import ChannelServiceDep

router = APIRouter(prefix="/channels", tags=["Channels & Omnichannel"])


@router.get("/config", response_model=ChannelGlobalConfigRead)
async def get_channel_config(
    _admin: AdminPrincipalDep, svc: ChannelServiceDep
) -> ChannelGlobalConfigRead:
    return ChannelGlobalConfigRead.model_validate(await svc.get_global_config())


@router.put("/config", response_model=ChannelGlobalConfigRead)
async def update_channel_config(
    payload: ChannelGlobalConfigUpdate, _admin: AdminPrincipalDep, svc: ChannelServiceDep
) -> ChannelGlobalConfigRead:
    cfg = await svc.update_global_config(
        app_name=payload.app_name,
        verify_token=payload.verify_token,
        app_secret=payload.app_secret,
        graph_api_version=payload.graph_api_version,
    )
    return ChannelGlobalConfigRead.model_validate(cfg)


@router.get("/overview")
async def get_channel_overview(
    _principal: CurrentPrincipalDep,
    svc: ChannelServiceDep,
    days: int = 30,
) -> dict[str, Any]:
    """Return omnichannel KPI metrics, daily/account breakdowns, and awaiting-reply queue."""
    overview = await svc.get_overview_dashboard(days=days)
    return {
        "days": overview["days"],
        "awaiting_count": overview["awaiting_count"],
        "kpis": overview["kpis"],
        "by_account": overview["by_account"],
        "daily_chart": overview["daily_chart"],
        "totals_by_channel": overview["totals_by_channel"],
        "awaiting_replies": [
            {
                **row,
                "last_inbound_at": row["last_inbound_at"].isoformat(),
            }
            for row in overview["awaiting_replies"]
        ],
    }


@router.get("/accounts", response_model=list[ChannelAccountRead])
async def list_channel_accounts(
    _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> list[ChannelAccountRead]:
    return [ChannelAccountRead.model_validate(a) for a in await svc.list_accounts()]


@router.post("/accounts", response_model=ChannelAccountRead, status_code=status.HTTP_201_CREATED)
async def create_channel_account(
    payload: ChannelAccountCreate, _admin: AdminPrincipalDep, svc: ChannelServiceDep
) -> ChannelAccountRead:
    acct = await svc.create_account(
        platform=payload.platform,
        name=payload.name,
        external_account_id=payload.external_account_id,
        access_token=payload.access_token,
        verify_token=payload.verify_token,
        webhook_secret=payload.webhook_secret,
        ai_auto_reply=payload.ai_auto_reply,
        ai_require_approval=payload.ai_require_approval,
        agent_id=payload.agent_id,
    )
    return ChannelAccountRead.model_validate(acct)


@router.get("/accounts/{account_id}", response_model=ChannelAccountDetailRead)
async def get_channel_account_detail(
    account_id: int, _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> ChannelAccountDetailRead:
    detail = await svc.get_account_detail(account_id)
    return ChannelAccountDetailRead(
        account=ChannelAccountRead.model_validate(detail["account"]),
        stats=ChannelAccountStatsRead.model_validate(detail["stats"]),
    )


@router.patch("/accounts/{account_id}", response_model=ChannelAccountRead)
async def update_channel_account(
    account_id: int,
    payload: ChannelAccountUpdate,
    _admin: AdminPrincipalDep,
    svc: ChannelServiceDep,
) -> ChannelAccountRead:
    acct = await svc.update_account(
        account_id,
        name=payload.name,
        external_account_id=payload.external_account_id,
        access_token=payload.access_token,
        verify_token=payload.verify_token,
        webhook_secret=payload.webhook_secret,
        is_active=payload.is_active,
        ai_auto_reply=payload.ai_auto_reply,
        ai_require_approval=payload.ai_require_approval,
    )
    return ChannelAccountRead.model_validate(acct)


@router.delete("/accounts/{account_id}", response_model=ChannelAccountDeleteResponse)
async def delete_channel_account(
    account_id: int,
    _admin: AdminPrincipalDep,
    svc: ChannelServiceDep,
    force: bool = False,
) -> ChannelAccountDeleteResponse:
    outcome = await svc.delete_or_deactivate_account(account_id, force=force)
    return ChannelAccountDeleteResponse(
        outcome="deactivated" if outcome == "deactivated" else "deleted",
        account_id=account_id,
    )


@router.post("/accounts/{account_id}/verify", response_model=TokenVerifyResponse)
async def verify_channel_account(
    account_id: int, _admin: AdminPrincipalDep, svc: ChannelServiceDep
) -> TokenVerifyResponse:
    result = await svc.verify_account_connection(account_id)
    account = await svc.get_account(account_id)
    return TokenVerifyResponse(
        level=result.level,
        message=result.message,
        account=ChannelAccountRead.model_validate(account),
    )


@router.get("/accounts/{account_id}/instagram", response_model=InstagramAccountSnapshotRead)
async def get_instagram_account_snapshot(
    account_id: int,
    _principal: CurrentPrincipalDep,
    svc: ChannelServiceDep,
    after: str = "",
    before: str = "",
    limit: int = 9,
) -> InstagramAccountSnapshotRead:
    detail = await svc.get_account_detail(
        account_id, after=after, before=before, media_limit=limit
    )
    rules = list(detail["rules_by_media"].values())
    return InstagramAccountSnapshotRead(
        profile=detail["profile"],
        profile_error=detail["profile_error"],
        media=detail["media"],
        media_error=detail["media_error"],
        next_cursor=detail["next_cursor"],
        prev_cursor=detail["prev_cursor"],
        rules=[AutoReplyRuleRead.model_validate(r) for r in rules],
    )


@router.get("/contacts", response_model=list[ChannelContactRead])
async def list_channel_contacts(
    _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> list[ChannelContactRead]:
    return [ChannelContactRead.model_validate(c) for c in await svc.list_contacts()]


@router.get("/contacts/{contact_id}/messages", response_model=list[ChannelMessageRead])
async def list_contact_messages(
    contact_id: int, _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> list[ChannelMessageRead]:
    return [
        ChannelMessageRead.model_validate(m) for m in await svc.list_contact_messages(contact_id)
    ]


@router.post("/send", response_model=ChannelMessageRead, status_code=status.HTTP_201_CREATED)
async def send_channel_message(
    payload: ChannelSendRequest, principal: StaffPrincipalDep, svc: ChannelServiceDep
) -> ChannelMessageRead:
    msg = await svc.send_message(
        account_id=payload.account_id,
        contact_id=payload.contact_id,
        text=payload.text,
        sent_by_id=principal.user_id,
    )
    return ChannelMessageRead.model_validate(msg)


@router.get("/approvals", response_model=list[PendingAIReplyRead])
async def list_pending_approvals(
    _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> list[PendingAIReplyRead]:
    return [PendingAIReplyRead.model_validate(p) for p in await svc.list_pending_approvals()]


@router.post("/approvals/{pending_id}", response_model=PendingAIReplyRead)
async def resolve_approval(
    pending_id: int,
    payload: ApprovalDecisionRequest,
    principal: StaffPrincipalDep,
    svc: ChannelServiceDep,
) -> PendingAIReplyRead:
    res = await svc.resolve_pending_reply(
        pending_id=pending_id,
        decision=payload.decision,
        edited_text=payload.edited_text,
        actor_id=principal.user_id,
    )
    return PendingAIReplyRead.model_validate(res)


@router.get("/auto-rules", response_model=list[AutoReplyRuleRead])
async def list_auto_rules(
    _principal: CurrentPrincipalDep, svc: ChannelServiceDep
) -> list[AutoReplyRuleRead]:
    return [AutoReplyRuleRead.model_validate(r) for r in await svc.list_autorules()]


@router.post("/auto-rules", response_model=AutoReplyRuleRead, status_code=status.HTTP_201_CREATED)
async def create_auto_rule(
    payload: AutoReplyRuleCreate, _staff: StaffPrincipalDep, svc: ChannelServiceDep
) -> AutoReplyRuleRead:
    rule = await svc.upsert_autorule(
        account_id=payload.account_id,
        name=payload.name,
        media_id=payload.media_id,
        keywords=payload.keywords,
        reply_text=payload.reply_text,
        public_reply=payload.public_reply,
        is_active=payload.is_active,
    )
    return AutoReplyRuleRead.model_validate(rule)


@router.delete("/accounts/{account_id}/auto-rules", status_code=status.HTTP_204_NO_CONTENT)
async def delete_auto_rule(
    account_id: int,
    _admin: AdminPrincipalDep,
    svc: ChannelServiceDep,
    media_id: str = "",
) -> None:
    await svc.remove_autorule(account_id, media_id)
