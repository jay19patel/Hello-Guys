"""Unified inbox, human handoff & public widget router."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.dependencies import CacheDep, RealtimeHubDep, UnitOfWorkDep
from app.core.rate_limit import RateLimiter
from app.modules.auth_identity.dependencies import CurrentPrincipalDep, StaffPrincipalDep
from app.modules.cms.repositories.cms_repository import SiteSettingsRepository
from app.modules.conversations.services import ConversationsService
from app.modules.hello_guy_ai.api.schemas import MessageRead, ThreadRead
from app.modules.hello_guy_ai.dependencies import ChatServiceDep
from app.modules.hello_guy_ai.models.ai_models import Thread
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled

router = APIRouter(tags=["Conversations & Inbox"])
_public_chat_limiter = RateLimiter(scope="public_widget_chat", max_requests=40, window_seconds=3600)


def get_conversations_service(uow: UnitOfWorkDep, realtime: RealtimeHubDep) -> ConversationsService:
    return ConversationsService(uow=uow, session=uow.session, realtime=realtime)


ConversationsDep = Annotated[ConversationsService, Depends(get_conversations_service)]


class HumanReplyRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=4000)


class PublicChatStartRequest(BaseModel):
    title: str = "Website Visitor"


class PublicMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=4000)


@router.get("/inbox", summary="List unified omnichannel conversations (AI + Meta/Telegram)")
async def list_inbox(
    _principal: CurrentPrincipalDep,
    conv: ConversationsDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    return await conv.list_unified_inbox(limit=limit)


@router.get("/website-chats/{thread_id}/messages", response_model=list[MessageRead])
async def website_chat_transcript(
    thread_id: str, _principal: CurrentPrincipalDep, conv: ConversationsDep
) -> list[MessageRead]:
    """Viewer+ reads a website chat (Django WebsiteChatView); /ai/threads is owner/admin-only."""
    return [MessageRead.model_validate(m) for m in await conv.visitor_transcript(thread_id)]


@router.post("/website-chats/{thread_id}/take", response_model=ThreadRead)
async def take_website_chat(
    thread_id: str, principal: StaffPrincipalDep, conv: ConversationsDep
) -> ThreadRead:
    return ThreadRead.model_validate(await conv.take_over(thread_id, principal))


@router.post("/website-chats/{thread_id}/release", response_model=ThreadRead)
async def release_website_chat(
    thread_id: str, principal: StaffPrincipalDep, conv: ConversationsDep
) -> ThreadRead:
    return ThreadRead.model_validate(await conv.release(thread_id, principal))


@router.post(
    "/website-chats/{thread_id}/reply",
    response_model=MessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def reply_website_chat(
    thread_id: str,
    payload: HumanReplyRequest,
    principal: StaffPrincipalDep,
    conv: ConversationsDep,
) -> MessageRead:
    msg = await conv.reply_as_human(thread_id=thread_id, body=payload.body, actor=principal)
    return MessageRead.model_validate(msg)


# ---------------- Public Anonymous Website Chat Widget ----------------


@router.post("/ai/public/threads", response_model=ThreadRead, status_code=status.HTTP_201_CREATED)
async def start_public_thread(
    payload: PublicChatStartRequest,
    request: Request,
    cache: CacheDep,
    uow: UnitOfWorkDep,
    chat: ChatServiceDep,
) -> ThreadRead:
    await _public_chat_limiter.enforce(request, cache)
    ai_on = await is_ai_enabled(uow.session)
    if ai_on:
        await chat.ensure_default_agents()
    thread = Thread(
        agent_id="website_assistant",
        title=payload.title[:200],
        source="public_widget",
        human_mode=not ai_on,
        needs_human=not ai_on,
    )
    uow.session.add(thread)
    await uow.commit()
    return ThreadRead.model_validate(thread)


@router.post("/ai/public/threads/{thread_id}/handoff", response_model=ThreadRead)
async def public_request_human(
    thread_id: str, request: Request, cache: CacheDep, conv: ConversationsDep
) -> ThreadRead:
    await _public_chat_limiter.enforce(request, cache)
    return ThreadRead.model_validate(await conv.request_human(thread_id))


@router.get("/ai/public/threads/{thread_id}/messages", response_model=list[MessageRead])
async def public_list_messages(thread_id: str, conv: ConversationsDep) -> list[MessageRead]:
    return [MessageRead.model_validate(m) for m in await conv.visitor_transcript(thread_id)]


@router.post("/ai/public/threads/{thread_id}/messages")
async def public_send_message(
    thread_id: str,
    payload: PublicMessageRequest,
    request: Request,
    cache: CacheDep,
    uow: UnitOfWorkDep,
    conv: ConversationsDep,
    chat: ChatServiceDep,
) -> dict[str, Any]:
    await _public_chat_limiter.enforce(request, cache)
    thread = await conv.get_website_thread(thread_id)  # 404 for unknown / non-widget threads

    settings = await SiteSettingsRepository(uow.session).get_singleton()
    ai_on = await is_ai_enabled(uow.session)
    if not ai_on or thread.human_mode or not settings.chat_ai_replies:
        await conv.queue_visitor_message(thread, payload.content)
        return {"ok": True, "mode": "human_queue", "reply": None}
    # chat.send_message stores the visitor's message itself; adding it here too duplicated it.

    from app.core.permissions import AuthenticatedPrincipal, UserRole

    anon_actor = AuthenticatedPrincipal(
        user_id=0, username="website-bot", role=UserRole.SYSTEM_BOT, is_system_bot=True
    )
    run, reply = await chat.send_message(
        thread_id=thread.id, content=payload.content, actor=anon_actor
    )
    return {
        "ok": True,
        "mode": "ai",
        "run_status": run.status,
        "reply": MessageRead.model_validate(reply).model_dump() if reply else None,
    }
