"""SSR & HTMX routes for Multi-Agent Studio, Unified Inbox, Ops, Channels, and Settings."""

from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.dependencies import CipherDep, UnitOfWorkDep
from app.modules.channels.dependencies import ChannelServiceDep
from app.modules.conversations.router import ConversationsDep
from app.modules.google_workspace.dependencies import GoogleOAuthDep
from app.modules.hello_guy_ai.dependencies import AIConsoleDep, ChatServiceDep
from app.modules.hello_guy_ai.services.ai_mode import build_hub_ai_status
from app.modules.hello_guy_ai.services.meeting_service import (
    resolve_effective_livekit,
    resolve_effective_stt,
)
from app.modules.hello_guy_ai.services.voice_service import VOICE_CHOICES, language_voices
from app.modules.webhooks_gateway.dependencies import WebhookGatewayDep
from app.modules.workspace_ops.dependencies import AuditJobServiceDep, BriefServiceDep
from app.shared.schemas import PageParams
from app.web.deps import (
    WebAdminDep,
    WebSessionDep,
    external_base_url,
    redirect_see_other,
    render_page,
)

router = APIRouter()


@router.post("/web/hub/ai-toggle")
async def web_toggle_ai_mode(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    enabled: Annotated[str, Form()] = "",
    return_to: Annotated[str, Form()] = "/",
) -> Response:
    next_state = enabled.strip().lower() in ("1", "true", "on", "yes")
    await console.update_settings(ai_enabled=next_state)
    safe_target = return_to if return_to.startswith("/") and not return_to.startswith("//") else "/"
    return redirect_see_other(safe_target, request=request)


@router.get("/ai/analytics")
async def ai_analytics_page(
    request: Request,
    session: WebSessionDep,
    chat: ChatServiceDep,
    console: AIConsoleDep,
    period: str = "30d",
    agent_id: str = "",
    status: str = "",
    q: str = "",
    page: int = 1,
    page_size: int = 15,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    agents = await chat.list_available_agents()
    dash = await console.get_dashboard_details(
        period=period,
        redis_client=getattr(request.app.state, "redis", None),
        agent_id=agent_id,
        status=status,
        q=q,
        page=page,
        page_size=page_size,
    )
    triggers = await console.list_triggers()
    return render_page(
        request,
        "ai_analytics.html",
        session=session,
        active_module="ai",
        active_nav="ai_analytics",
        page_title="AI Analytics & Running Agents",
        period=period,
        filter_agent_id=agent_id.strip(),
        filter_status=status.strip().lower(),
        filter_q=q.strip(),
        agents=agents,
        dash=dash,
        triggers=triggers,
    )


@router.get("/ai/meeting")
async def ai_meeting_page(
    request: Request,
    session: WebSessionDep,
    chat: ChatServiceDep,
    agent: str = "",
    thread_id: str | None = None,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    all_agents = await chat.list_available_agents()
    agents = [a for a in all_agents if a.in_meeting and a.agent_id != "website_assistant"]
    if not agents:
        agents = all_agents
    agent_lookup = {a.agent_id: a for a in all_agents}

    threads_page = await chat.list_threads(
        actor=session.principal,
        params=PageParams(page=1, page_size=30),
        exclude_sources=("delegation",),
    )
    threads = list(threads_page.items)
    summaries = await chat.summarize_threads([t.id for t in threads])

    thread_cards: list[dict[str, object]] = []
    for t in threads:
        info = summaries.get(t.id, {})
        ag = agent_lookup.get(t.agent_id)
        raw_title = (t.title or "").strip()
        is_generic = raw_title.startswith("Meeting ·") or raw_title.startswith("Chat with")
        display_title = (
            str(info.get("first_user") or "")
            if is_generic and info.get("first_user")
            else raw_title
        ) or (ag.name if ag else t.agent_id)
        last_at = info.get("last_at") or t.updated_at
        thread_cards.append(
            {
                "id": t.id,
                "agent_id": t.agent_id,
                "agent_name": ag.name if ag else t.agent_id.replace("_", " ").title(),
                "agent_accent": (ag.accent if ag else "") or "#6366f1",
                "display_title": display_title,
                "last_preview": str(info.get("last_preview") or "No messages yet"),
                "msg_count": int(info.get("count") or 0),
                "time_label": last_at.strftime("%b %d, %H:%M") if last_at else "",
            }
        )

    active = (
        next((t for t in threads if t.id == thread_id), None)
        if thread_id
        else (
            next((t for t in threads if t.agent_id == agent), None)
            if agent
            else (threads[0] if threads else None)
        )
    )
    raw_messages = (
        await chat.list_messages(active.id, session.principal) if active is not None else []
    )
    selected_agent = (
        agent
        or (active.agent_id if (thread_id and active is not None) else "auto")
    )
    active_agent_obj = agent_lookup.get(active.agent_id) if active is not None else None
    active_agent_label = active_agent_obj.name if active_agent_obj else selected_agent
    serialized_messages = [
        {
            "role": m.role,
            "content": m.content,
            "agent": "You" if m.role == "user" else active_agent_label,
        }
        for m in raw_messages
        if m.role in ("user", "assistant") and (m.content or "").strip()
    ]
    return render_page(
        request,
        "ai_meeting.html",
        session=session,
        active_module="ai",
        active_nav="ai_meeting",
        page_title="Meeting with AI",
        agents=agents,
        threads=thread_cards,
        active_thread=active,
        initial_messages=serialized_messages,
        selected_agent=selected_agent,
    )


@router.get("/agents")
async def agents_page(
    request: Request,
    session: WebSessionDep,
    chat: ChatServiceDep,
    console: AIConsoleDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    agents = await chat.list_available_agents()
    models = await console.list_llm_models() if session.is_admin else []
    dash = await console.get_dashboard_details(
        period="7d",
        redis_client=getattr(request.app.state, "redis", None),
    )
    triggers = await console.list_triggers()
    return render_page(
        request,
        "agents.html",
        session=session,
        active_module="ai",
        active_nav="agents",
        page_title="AI Agents",
        agents=agents,
        models=models,
        dash=dash,
        triggers=triggers,
    )


@router.post("/web/agents/threads")
async def web_create_agent_thread(
    request: Request,
    session: WebSessionDep,
    chat: ChatServiceDep,
    agent_id: Annotated[str, Form()] = "general_assistant",
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    created = await chat.create_thread(
        agent_id=agent_id, title=f"Chat with {agent_id}", actor=session.principal
    )
    return redirect_see_other(f"/ai/meeting?thread_id={created.id}", request=request)


@router.post("/web/agents/threads/{thread_id}/reset")
async def web_reset_agent_thread(
    request: Request,
    thread_id: str,
    session: WebSessionDep,
    chat: ChatServiceDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    await chat.reset_thread_runs(thread_id=thread_id, actor=session.principal)
    return redirect_see_other(f"/ai/meeting?thread_id={thread_id}", request=request)


@router.post("/web/agents/threads/{thread_id}/delete")
async def web_delete_agent_thread(
    request: Request,
    thread_id: str,
    session: WebSessionDep,
    chat: ChatServiceDep,
) -> Response:
    if not session.ai_enabled:
        return redirect_see_other("/", request=request)
    await chat.delete_thread(thread_id=thread_id, actor=session.principal)
    return redirect_see_other("/ai/meeting", request=request)


@router.get("/inbox")
async def inbox_page(
    request: Request,
    session: WebSessionDep,
    conv: ConversationsDep,
    channels: ChannelServiceDep,
    kind: str = "",
    selected_id: str = "",
) -> Response:
    items = await conv.list_unified_inbox(limit=50)
    selected: dict[str, object] | None = None
    if selected_id:
        for item in items:
            if kind == "contact" and str(item.get("contact_id", "")) == selected_id:
                selected = item
                break
            if (
                kind != "contact"
                and str(item.get("id", "")) == selected_id
                and not item.get("contact_id")
            ):
                selected = item
                break
    if selected is None and items:
        selected = items[0]

    messages: list[object] = []
    if selected is not None:
        if selected.get("contact_id"):
            messages = list(await channels.list_contact_messages(int(str(selected["contact_id"]))))
        else:
            messages = list(await conv.visitor_transcript(str(selected["id"])))

    return render_page(
        request,
        "inbox.html",
        session=session,
        active_module="channels",
        active_nav="inbox",
        page_title="Unified Inbox",
        items=items,
        selected=selected,
        messages=messages,
    )


@router.post("/web/inbox/handoff/{thread_id}")
async def web_inbox_handoff(
    request: Request,
    thread_id: str,
    session: WebSessionDep,
    conv: ConversationsDep,
    action: str = "take",
) -> Response:
    if action == "release":
        await conv.release(thread_id)
    else:
        await conv.take_over(thread_id, session.principal)
    return redirect_see_other(f"/inbox?kind=chat&selected_id={thread_id}", request=request)


@router.post("/web/inbox/reply")
async def web_inbox_reply(
    request: Request,
    session: WebSessionDep,
    conv: ConversationsDep,
    channels: ChannelServiceDep,
    kind: Annotated[str, Form()],
    selected_id: Annotated[str, Form()],
    text: Annotated[str, Form()],
) -> Response:
    if kind == "contact":
        contacts = await channels.list_contacts()
        cid = int(selected_id)
        contact = next((c for c in contacts if c.id == cid), None)
        if contact is not None:
            await channels.send_message(
                account_id=contact.account_id,
                contact_id=cid,
                text=text,
                sent_by_id=session.principal.user_id,
            )
    else:
        await conv.reply_as_human(thread_id=selected_id, body=text, actor=session.principal)
    return redirect_see_other(f"/inbox?kind={kind}&selected_id={selected_id}", request=request)


@router.get("/ops")
async def ops_page(
    request: Request,
    session: WebSessionDep,
    audit_jobs: AuditJobServiceDep,
    briefs_svc: BriefServiceDep,
    tab: str = "",
) -> Response:
    default_tab = "jobs" if session.is_admin else "briefs"
    active_tab = tab or default_tab
    briefs = await briefs_svc.list_briefs(params=PageParams(page=1, page_size=30))

    job_stats = None
    jobs: list[object] = []
    schedulers: list[dict[str, object]] = []
    audits: list[object] = []
    if session.is_admin:
        job_stats = await audit_jobs.get_job_stats(
            redis_client=getattr(request.app.state, "redis", None)
        )
        jobs = list((await audit_jobs.list_jobs(params=PageParams(page=1, page_size=50))).items)
        schedulers = await audit_jobs.list_schedulers()
        audits = list((await audit_jobs.list_audits(params=PageParams(page=1, page_size=50))).items)

    return render_page(
        request,
        "ops.html",
        session=session,
        active_module="core",
        active_nav="briefs" if active_tab == "briefs" else f"ops_{active_tab}",
        page_title="Ops, Jobs & Briefs",
        tab=active_tab,
        briefs=briefs.items,
        job_stats=job_stats,
        jobs=jobs,
        schedulers=schedulers,
        audits=audits,
    )


@router.post("/web/ops/jobs/trigger")
async def web_trigger_job(
    request: Request,
    session: WebSessionDep,
    audit_jobs: AuditJobServiceDep,
    job_name: str = "ping_worker",
    return_to: str = "/ops",
) -> Response:
    if session.is_admin:
        await audit_jobs.trigger_job(
            job_name=job_name,
            actor_id=session.principal.user_id,
            session_factory=request.app.state.session_factory,
            realtime=request.app.state.realtime_hub,
        )
    return redirect_see_other(return_to, request=request)


@router.post("/web/ops/briefs/generate")
async def web_generate_brief(
    request: Request,
    session: WebSessionDep,
    briefs_svc: BriefServiceDep,
    title: Annotated[str, Form()] = "",
) -> Response:
    await briefs_svc.generate_brief(
        title=title.strip() or "Daily Workspace Brief",
        target_type="workspace",
        target_id="today",
        app_scope="workspace",
        source="manual",
        for_user_id=session.principal.user_id,
        created_by_id=session.principal.user_id,
    )
    return redirect_see_other("/ops?tab=briefs", request=request)


@router.post("/web/ops/briefs/{brief_id}/pin")
async def web_pin_brief(
    request: Request,
    brief_id: int,
    _session: WebSessionDep,
    briefs_svc: BriefServiceDep,
    pinned: bool = True,
) -> Response:
    await briefs_svc.update_brief(brief_id, is_pinned=pinned)
    return redirect_see_other("/ops?tab=briefs", request=request)


@router.post("/web/ops/briefs/{brief_id}/archive")
async def web_archive_brief(
    request: Request,
    brief_id: int,
    _session: WebSessionDep,
    briefs_svc: BriefServiceDep,
) -> Response:
    await briefs_svc.update_brief(brief_id, status="archived")
    return redirect_see_other("/ops?tab=briefs", request=request)


async def _build_channels_page(
    request: Request,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    webhooks: WebhookGatewayDep,
    *,
    tab: str = "overview",
    days: int = 30,
    page: int = 1,
    page_size: int = 15,
    wh_provider: str = "",
    wh_status: str = "",
    wh_q: str = "",
    verify_result: dict[str, Any] | None = None,
    toast: str = "",
) -> Response:
    accounts = await channels.list_accounts()
    account_stats = await channels.list_account_summaries()
    overview = await channels.get_overview_dashboard(days=days)
    approvals = await channels.list_pending_approvals()

    clean_ps = page_size if page_size in (10, 15, 25, 50) else 15
    clean_page = max(1, page)
    logs_page = await webhooks.list_logs(
        provider=wh_provider.strip() or None,
        status=wh_status.strip() or None,
        query=wh_q.strip() or None,
        params=PageParams(page=clean_page, page_size=clean_ps),
    )
    accounts_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for acc in accounts:
        info = {
            "id": acc.id,
            "name": acc.name,
            "platform": acc.platform,
            "external_account_id": acc.external_account_id,
        }
        accounts_lookup[(acc.platform, acc.external_account_id)] = info
        accounts_lookup[("", acc.external_account_id)] = info
        accounts_lookup[(acc.platform, str(acc.id))] = info
    logs_enriched = [
        webhooks.describe_log(entry, accounts_lookup=accounts_lookup) for entry in logs_page.items
    ]

    global_config = await channels.get_global_config()
    base = external_base_url(request)
    return render_page(
        request,
        "channels.html",
        session=session,
        active_module="channels",
        active_nav=f"channels_{tab}",
        page_title="Channels & Webhooks",
        toast=toast,
        tab=tab,
        accounts=accounts,
        account_stats=account_stats,
        overview=overview,
        approvals=approvals,
        logs=logs_page.items,
        logs_enriched=logs_enriched,
        logs_page=logs_page,
        wh_filters={
            "provider": wh_provider.strip(),
            "status": wh_status.strip(),
            "q": wh_q.strip(),
            "page_size": clean_ps,
        },
        global_config=global_config,
        meta_webhook_url=f"{base}/api/v1/webhooks/meta",
        telegram_webhook_base=f"{base}/api/v1/webhooks/telegram",
        verify_result=verify_result,
    )


async def _build_account_detail_page(
    request: Request,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    account_id: int,
    *,
    after: str = "",
    before: str = "",
    media_limit: int = 9,
    media_open: bool = False,
    verify_result: dict[str, Any] | None = None,
    toast: str = "",
) -> Response:
    detail = await channels.get_account_detail(
        account_id, after=after, before=before, media_limit=media_limit
    )
    account = detail["account"]
    base = external_base_url(request)
    tg_url = f"{base}/api/v1/webhooks/telegram/{account.external_account_id}"
    return render_page(
        request,
        "channel_account_detail.html",
        session=session,
        active_module="channels",
        active_nav="channels_accounts",
        page_title=f"{account.name} · Channels",
        toast=toast,
        meta_webhook_url=f"{base}/api/v1/webhooks/meta",
        telegram_webhook_url=tg_url,
        verify_result=verify_result,
        media_open=media_open or bool(after or before),
        **detail,
    )


@router.get("/channels")
async def channels_page(
    request: Request,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    webhooks: WebhookGatewayDep,
    tab: str = "overview",
    days: int = 30,
    page: int = 1,
    page_size: int = 15,
    wh_provider: str = "",
    wh_status: str = "",
    wh_q: str = "",
) -> Response:
    return await _build_channels_page(
        request,
        session,
        channels,
        webhooks,
        tab=tab,
        days=days,
        page=page,
        page_size=page_size,
        wh_provider=wh_provider,
        wh_status=wh_status,
        wh_q=wh_q,
    )


@router.get("/channels/accounts/{account_id}")
async def channel_account_detail_page(
    request: Request,
    account_id: int,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    after: str = "",
    before: str = "",
    media_limit: int = 9,
    media_open: bool = False,
    verified: str = "",
) -> Response:
    verify_result: dict[str, Any] | None = None
    if verified in ("ok", "warn", "error"):
        acct = await channels.get_account(account_id)
        if verified == "ok":
            msg = f"Connection verified ({acct.token_health})."
        else:
            msg = acct.token_error or f"Verification finished with status: {verified}."
        verify_result = {"level": verified, "message": msg}
    return await _build_account_detail_page(
        request,
        session,
        channels,
        account_id,
        after=after,
        before=before,
        media_limit=media_limit,
        media_open=media_open,
        verify_result=verify_result,
    )


@router.post("/web/channels/config")
async def web_update_channel_config(
    request: Request,
    _session: WebAdminDep,
    channels: ChannelServiceDep,
    app_name: Annotated[str, Form()] = "",
    verify_token: Annotated[str, Form()] = "",
    app_secret: Annotated[str, Form()] = "",
    graph_api_version: Annotated[str, Form()] = "",
) -> Response:
    await channels.update_global_config(
        app_name=app_name.strip() or None,
        verify_token=verify_token.strip() or None,
        app_secret=app_secret.strip() or None,
        graph_api_version=graph_api_version.strip() or None,
    )
    return redirect_see_other("/channels?tab=accounts", request=request)


@router.post("/web/channels/accounts")
async def web_connect_channel(
    request: Request,
    _session: WebAdminDep,
    channels: ChannelServiceDep,
    platform: Annotated[str, Form()],
    name: Annotated[str, Form()],
    external_account_id: Annotated[str, Form()],
    access_token: Annotated[str, Form()] = "",
    webhook_secret: Annotated[str, Form()] = "",
    verify_token: Annotated[str, Form()] = "",
) -> Response:
    acct = await channels.create_account(
        platform=platform,
        name=name,
        external_account_id=external_account_id,
        access_token=access_token,
        verify_token=verify_token,
        webhook_secret=webhook_secret,
    )
    return redirect_see_other(f"/channels/accounts/{acct.id}", request=request)


@router.post("/web/channels/accounts/{account_id}/verify")
async def web_verify_channel_account(
    request: Request,
    account_id: int,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    webhooks: WebhookGatewayDep,
    return_to: Annotated[str, Form()] = "detail",
) -> Response:
    result = await channels.verify_account_connection(account_id)
    if request.headers.get("hx-request") == "true":
        payload = {"level": result.level, "message": result.message, "account_id": account_id}
        if return_to == "channels":
            return await _build_channels_page(
                request,
                session,
                channels,
                webhooks,
                tab="accounts",
                verify_result=payload,
                toast=result.message,
            )
        return await _build_account_detail_page(
            request,
            session,
            channels,
            account_id,
            verify_result=payload,
            toast=result.message,
        )
    target = (
        "/channels?tab=accounts"
        if return_to == "channels"
        else f"/channels/accounts/{account_id}?verified={result.level}"
    )
    return redirect_see_other(target, request=request)


@router.post("/web/channels/accounts/{account_id}/ai-settings")
async def web_update_channel_ai_settings(
    request: Request,
    account_id: int,
    _session: WebAdminDep,
    channels: ChannelServiceDep,
    ai_auto_reply: Annotated[str, Form()] = "",
    ai_require_approval: Annotated[str, Form()] = "",
) -> Response:
    await channels.update_ai_settings(
        account_id,
        ai_auto_reply=bool(ai_auto_reply),
        ai_require_approval=bool(ai_require_approval),
    )
    return redirect_see_other(f"/channels/accounts/{account_id}", request=request)


@router.post("/web/channels/accounts/{account_id}/edit")
async def web_edit_channel_account(
    request: Request,
    account_id: int,
    _session: WebAdminDep,
    channels: ChannelServiceDep,
    name: Annotated[str, Form()],
    external_account_id: Annotated[str, Form()],
    access_token: Annotated[str, Form()] = "",
    verify_token: Annotated[str, Form()] = "",
    webhook_secret: Annotated[str, Form()] = "",
    is_active: Annotated[str, Form()] = "",
) -> Response:
    await channels.update_account(
        account_id,
        name=name,
        external_account_id=external_account_id,
        access_token=access_token,
        verify_token=verify_token,
        webhook_secret=webhook_secret,
        is_active=bool(is_active),
    )
    return redirect_see_other(f"/channels/accounts/{account_id}", request=request)


@router.post("/web/channels/accounts/{account_id}/delete")
async def web_delete_channel_account(
    request: Request,
    account_id: int,
    _session: WebAdminDep,
    channels: ChannelServiceDep,
    force: bool = False,
) -> Response:
    await channels.delete_or_deactivate_account(account_id, force=force)
    return redirect_see_other("/channels?tab=accounts", request=request)


@router.post("/web/channels/accounts/{account_id}/autorules")
async def web_save_channel_autorule(
    request: Request,
    account_id: int,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    media_id: Annotated[str, Form()] = "",
    action: Annotated[str, Form()] = "save",
    is_active: Annotated[str, Form()] = "",
    reply_text: Annotated[str, Form()] = "",
    keywords: Annotated[str, Form()] = "",
    public_reply: Annotated[str, Form()] = "",
    after: Annotated[str, Form()] = "",
) -> Response:
    if not session.is_staff:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Staff access required.")
    suffix = f"?after={after}" if after else ""
    if action == "remove":
        if not session.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required."
            )
        await channels.remove_autorule(account_id, media_id)
        return redirect_see_other(f"/channels/accounts/{account_id}{suffix}", request=request)

    if reply_text.strip():
        await channels.upsert_autorule(
            account_id=account_id,
            media_id=media_id,
            reply_text=reply_text,
            keywords=keywords,
            public_reply=public_reply,
            is_active=bool(is_active),
        )
    return redirect_see_other(f"/channels/accounts/{account_id}{suffix}", request=request)


@router.post("/web/channels/approvals/{pending_id}")
async def web_resolve_approval(
    request: Request,
    pending_id: int,
    session: WebSessionDep,
    channels: ChannelServiceDep,
    decision: str = "approve",
) -> Response:
    await channels.resolve_pending_reply(
        pending_id=pending_id,
        decision=decision,
        edited_text=None,
        actor_id=session.principal.user_id,
    )
    return redirect_see_other("/channels?tab=approvals", request=request)


@router.post("/web/channels/webhooks/{log_id}/replay")
async def web_replay_webhook(
    request: Request,
    log_id: int,
    _session: WebSessionDep,
    webhooks: WebhookGatewayDep,
) -> Response:
    await webhooks.replay_log(log_id)
    return redirect_see_other("/channels?tab=webhooks", request=request)


@router.get("/settings")
async def settings_page(
    request: Request,
    session: WebAdminDep,
    uow: UnitOfWorkDep,
    console: AIConsoleDep,
    chat: ChatServiceDep,
    oauth: GoogleOAuthDep,
    cipher: CipherDep,
) -> Response:
    acct = await oauth.get_status()
    ai_cfg = await console.get_settings()
    ai_status = await build_hub_ai_status(
        uow.session,
        cipher=cipher,
        redis_client=getattr(request.app.state, "redis", None),
        probe_services=False,
    )
    models = await console.list_llm_models() if session.ai_enabled else []
    agents = await chat.list_available_agents() if session.ai_enabled else []
    return render_page(
        request,
        "settings.html",
        session=session,
        active_module="settings",
        active_nav="settings",
        page_title="Settings",
        models=models,
        agents=agents,
        ai_cfg=ai_cfg,
        ai_status=ai_status,
        voice_choices=VOICE_CHOICES,
        effective_voices=language_voices(ai_cfg),
        effective_stt=resolve_effective_stt(ai_cfg, cipher),
        effective_livekit=resolve_effective_livekit(ai_cfg, cipher),
        gstatus={
            "is_connected": bool(acct.refresh_token_encrypted),
            "email": acct.email,
            "calendar_id": acct.calendar_id,
        },
    )


@router.post("/web/settings/models")
async def web_save_llm_model(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    provider: Annotated[str, Form()] = "openai",
    kind: Annotated[str, Form()] = "chat",
    name: Annotated[str, Form()] = "default",
    model_id: Annotated[str, Form()] = "gpt-4o-mini",
    api_base: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
    is_default_chat: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.register_llm_model(
        name=name,
        kind=kind if kind in ("chat", "embedding", "image") else "chat",
        model_id=model_id,
        api_base=api_base,
        api_key=api_key,
        is_default=bool(is_default_chat),
        params={"provider": provider},
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/voices")
async def web_save_voices(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    tts_voice_en: Annotated[str, Form()] = "",
    tts_voice_hi: Annotated[str, Form()] = "",
    tts_voice_gu: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.update_settings(
        tts_voice_en=tts_voice_en,
        tts_voice_hi=tts_voice_hi,
        tts_voice_gu=tts_voice_gu,
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/stt")
async def web_save_stt(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    stt_base_url: Annotated[str, Form()] = "",
    stt_model: Annotated[str, Form()] = "",
    stt_api_key: Annotated[str, Form()] = "",
    clear_stt_api_key: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.update_settings(
        stt_base_url=stt_base_url,
        stt_model=stt_model,
        stt_api_key=stt_api_key,
        clear_stt_api_key=bool(clear_stt_api_key),
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/calling")
async def web_save_calling(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    livekit_url: Annotated[str, Form()] = "",
    livekit_public_url: Annotated[str, Form()] = "",
    livekit_api_key: Annotated[str, Form()] = "",
    livekit_api_secret: Annotated[str, Form()] = "",
    clear_livekit_api_secret: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.update_settings(
        livekit_url=livekit_url,
        livekit_public_url=livekit_public_url,
        livekit_api_key=livekit_api_key,
        livekit_api_secret=livekit_api_secret,
        clear_livekit_api_secret=bool(clear_livekit_api_secret),
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/research")
async def web_save_research(
    request: Request,
    _session: WebAdminDep,
    console: AIConsoleDep,
    research_topics: Annotated[str, Form()] = "",
    youtube_api_key: Annotated[str, Form()] = "",
    clear_youtube_api_key: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.update_settings(
        research_topics=research_topics,
        youtube_api_key=youtube_api_key,
        clear_youtube_api_key=bool(clear_youtube_api_key),
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/models/{model_id}/edit")
async def web_edit_llm_model(
    request: Request,
    model_id: int,
    _session: WebAdminDep,
    console: AIConsoleDep,
    name: Annotated[str, Form()] = "",
    provider: Annotated[str, Form()] = "",
    kind: Annotated[str, Form()] = "chat",
    llm_model_id: Annotated[str, Form()] = "",
    api_base: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
    clear_api_key: Annotated[str, Form()] = "",
    is_default: Annotated[str, Form()] = "",
    is_active: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.update_llm_model(
        model_id,
        name=name or None,
        kind=kind if kind in ("chat", "embedding", "image") else None,
        model_id=llm_model_id or None,
        api_base=api_base,
        api_key=api_key,
        clear_api_key=bool(clear_api_key),
        is_default=bool(is_default),
        is_active=bool(is_active),
        params={"provider": provider.strip()} if provider.strip() else None,
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/models/{model_id}/default")
async def web_set_default_model(
    request: Request,
    model_id: int,
    _session: WebAdminDep,
    console: AIConsoleDep,
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.set_default_llm_model(model_id)
    return redirect_see_other("/settings", request=request)


@router.delete("/web/settings/models/{model_id}")
async def web_delete_model(
    request: Request,
    model_id: int,
    _session: WebAdminDep,
    console: AIConsoleDep,
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    await console.delete_llm_model(model_id)
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/agents/{agent_id}/model")
async def web_assign_agent_model(
    request: Request,
    agent_id: str,
    _session: WebAdminDep,
    console: AIConsoleDep,
    llm_model_id: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    parsed_id = int(llm_model_id) if llm_model_id.strip() else None
    await console.assign_agent_model(agent_id=agent_id, llm_model_id=parsed_id)
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/agents/{agent_id}/profile")
async def web_update_agent_profile(
    request: Request,
    agent_id: str,
    _session: WebAdminDep,
    console: AIConsoleDep,
    role: Annotated[str, Form()] = "",
    voice: Annotated[str, Form()] = "",
    accent: Annotated[str, Form()] = "",
    llm_model_id: Annotated[str, Form()] = "",
    in_meeting: Annotated[str, Form()] = "",
) -> Response:
    if not _session.ai_enabled:
        return redirect_see_other("/settings", request=request)
    parsed_id = int(llm_model_id) if llm_model_id.strip() else None
    await console.update_agent_meeting_settings(
        agent_id,
        role=role,
        voice=voice,
        accent=accent,
        llm_model_id=parsed_id,
        update_llm=True,
        in_meeting=bool(in_meeting),
    )
    return redirect_see_other("/settings", request=request)


@router.post("/web/settings/google/config")
async def web_save_google_config(
    request: Request,
    _session: WebAdminDep,
    oauth: GoogleOAuthDep,
    client_id: Annotated[str, Form()],
    client_secret: Annotated[str, Form()] = "",
    refresh_token: Annotated[str, Form()] = "",
    calendar_id: Annotated[str, Form()] = "primary",
) -> Response:
    await oauth.configure_credentials(
        client_id=client_id,
        client_secret=client_secret,
        refresh_token=refresh_token,
        calendar_id=calendar_id,
    )
    return redirect_see_other("/settings", request=request)


@router.get("/web/settings/google/connect")
async def web_google_oauth_connect(
    request: Request,
    _session: WebAdminDep,
    oauth: GoogleOAuthDep,
) -> Response:
    callback_url = external_base_url(request) + "/google/callback"
    auth_url = await oauth.build_auth_url(redirect_uri=callback_url)
    return RedirectResponse(url=auth_url, status_code=303)
