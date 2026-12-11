"""REST router for omnichannel accounts, contacts, messages, Auto-DM, and AI approvals."""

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
    ChannelAccountRead,
    ChannelContactRead,
    ChannelGlobalConfigRead,
    ChannelGlobalConfigUpdate,
    ChannelMessageRead,
    ChannelSendRequest,
    PendingAIReplyRead,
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
    rule = await svc.create_autorule(
        account_id=payload.account_id,
        name=payload.name,
        media_id=payload.media_id,
        keywords=payload.keywords,
        reply_text=payload.reply_text,
    )
    return AutoReplyRuleRead.model_validate(rule)
