"""Inbox tools: who is waiting for a reply, reading a chat, replying, and broadcasts.

Nothing reaches a customer straight away. send_message and send_broadcast only stage a preview;
confirm_pending_send delivers it, and only after the person has answered in a NEW message, so
the AI can never preview and send in the same breath (also not through delegated agents).
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import CachePort, cache_get_json, cache_set_json
from app.core.email import OutgoingEmail
from app.modules.auth_identity.models.user import User
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.channels.repositories.channel_repository import ChannelMessageRepository
from app.modules.channels.services.channel_service import ChannelService
from app.modules.channels.services.overview_service import build_awaiting_queue
from app.modules.crm.models.crm_models import Activity, Customer
from app.modules.crm.services.customer_profile_service import CustomerProfileService
from app.modules.google_workspace.services.gmail_service import GMAIL_SEND_SCOPE, GmailService
from app.modules.hello_guy_ai.engine.lookups import (
    acting_user,
    choice,
    find_customer,
    pick,
    ref_text,
)
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry, ToolResult
from app.modules.hello_guy_ai.models.ai_models import Message, Thread
from app.modules.workspace_ops.services.notification_service import NotificationService

PUBLIC_WIDGET_SOURCE = "public_widget"  # conversations.services; importing it pulls in the CMS
# Meta only accepts free-text messages within 24 hours of the person's last message.
_WINDOW_PLATFORMS = ("whatsapp", "instagram", "facebook", "messenger")
_WINDOW = timedelta(hours=24)
# shortcut: sends run inline in the chat turn (~0.3 s each); move to a worker job past 100.
MAX_RECIPIENTS = 100
_PENDING_TTL = 30 * 60


def _label(contact: ChannelContact) -> str:
    return contact.name or contact.username or contact.phone or contact.external_user_id


def _personal(text: str, name: str) -> str:
    first = (name or "").strip().split(" ")[0]
    return text.replace("{name}", first if first and not first.isdigit() else "there")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def register_inbox_tools(
    registry: ToolRegistry,
    *,
    session: AsyncSession,
    channels: ChannelService,
    gmail: GmailService,
    notifier: NotificationService,
    cache: CachePort,
) -> None:
    from app.modules.hello_guy_ai.engine.domain_tools import FunctionalAgentTool

    profiles = CustomerProfileService(session)

    def _key(ctx: ToolContext) -> str:
        return f"ai:pending_send:{ctx.root_thread_id or ctx.thread_id}"

    async def _last_user_message_id(ctx: ToolContext) -> int:
        stmt = select(func.max(Message.id)).where(
            Message.thread_id == (ctx.root_thread_id or ctx.thread_id), Message.role == "user"
        )
        return int((await session.execute(stmt)).scalar_one() or 0)

    async def _last_incoming(contact_ids: list[int]) -> dict[int, datetime]:
        if not contact_ids:
            return {}
        rows = await session.execute(
            select(ChannelMessage.contact_id, func.max(ChannelMessage.created_at))
            .where(
                ChannelMessage.contact_id.in_(contact_ids),
                ChannelMessage.direction == "incoming",
            )
            .group_by(ChannelMessage.contact_id)
        )
        return {cid: _aware(at) for cid, at in rows.all() if at is not None}

    def _can_message(platform: str, last_in: datetime | None) -> bool:
        if platform not in _WINDOW_PLATFORMS:
            return True
        return last_in is not None and datetime.now(UTC) - last_in < _WINDOW

    async def _contact(ref: Any) -> tuple[ChannelContact, ChannelAccount]:
        raw = ref_text(ref, "contact")
        stmt = select(ChannelContact, ChannelAccount).join(
            ChannelAccount, ChannelAccount.id == ChannelContact.account_id
        )
        if raw.isdigit():
            row = (await session.execute(stmt.where(ChannelContact.id == int(raw)))).first()
            if row is not None:
                return row[0], row[1]
        pattern = f"%{raw.lstrip('@')}%"
        rows = (
            await session.execute(
                stmt.where(
                    or_(
                        ChannelContact.name.ilike(pattern),
                        ChannelContact.username.ilike(pattern),
                        ChannelContact.phone.ilike(pattern),
                        ChannelContact.external_user_id.ilike(pattern),
                    )
                ).limit(10)
            )
        ).all()
        contact = pick(
            [r[0] for r in rows],
            raw,
            "contact",
            _label,
            lambda c: f"{_label(c)} on {next(a.platform for x, a in rows if x is c)}",
        )
        return contact, next(a for x, a in rows if x is contact)

    async def _need_gmail() -> None:
        if not await gmail.has_scope(GMAIL_SEND_SCOPE):
            raise ValueError(
                "Gmail is not connected with send permission. Connect Google (with Gmail) on the "
                "Google page, then try again."
            )

    async def _stage(
        ctx: ToolContext,
        user_id: int,
        recipients: list[dict[str, Any]],
        text: str,
        subject: str,
        notes: list[str],
    ) -> ToolResult:
        if len(recipients) > MAX_RECIPIENTS:
            raise ValueError(
                f"{len(recipients)} recipients is over the limit of {MAX_RECIPIENTS} per send. "
                "Narrow it down (lifecycle_stage, tag or platform) and send in parts."
            )
        await cache_set_json(
            cache,
            _key(ctx),
            {
                "user_id": user_id,
                "after_message_id": await _last_user_message_id(ctx),
                "text": text,
                "subject": subject,
                "recipients": recipients,
            },
            ttl_seconds=_PENDING_TTL,
        )
        return ToolResult(
            ok=True,
            data={
                "status": "waiting_for_confirmation",
                "nothing_sent_yet": True,
                "recipients_count": len(recipients),
                "recipients": [r["name"] for r in recipients[:20]],
                "via": sorted({r.get("platform") or r["kind"] for r in recipients}),
                "subject": subject,
                "preview": _personal(text, recipients[0]["name"]),
                "notes": notes,
                "next_step": (
                    "Show this preview and the recipients to the user and ask them to confirm. "
                    "Only after they say yes in their next message, call confirm_pending_send."
                ),
            },
        )

    # ---- Reading -------------------------------------------------------------

    async def _awaiting(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx)
        limit = max(1, min(int(args.get("limit") or 20), 50))
        rows = await ChannelMessageRepository(session).list_recent_non_comment_rows()
        ids = list({r[1] for r in rows})
        contacts = (
            {
                c.id: c
                for c in (
                    await session.execute(select(ChannelContact).where(ChannelContact.id.in_(ids)))
                ).scalars()
            }
            if ids
            else {}
        )
        accounts = {a.id: a for a in (await session.execute(select(ChannelAccount))).scalars()}
        queue = build_awaiting_queue(rows, contacts, accounts, datetime.now(UTC))[:limit]
        last_in = await _last_incoming([int(item["contact_id"]) for item in queue])
        out: list[dict[str, Any]] = []
        for item in queue:
            linked = await profiles.customer_for_contact(int(item["contact_id"]))
            out.append(
                {
                    "contact_id": item["contact_id"],
                    "name": item["contact_name"],
                    "platform": item["platform"],
                    "account": item["account_name"],
                    "waiting_for": item["wait_label"],
                    "unanswered_messages": item["unanswered_count"],
                    "last_message": str(item["last_message_text"])[:200],
                    "crm_customer": {"id": linked.id, "name": linked.name} if linked else None,
                    "can_reply_now": _can_message(
                        str(item["platform"]), last_in.get(int(item["contact_id"]))
                    ),
                }
            )
        website = (
            await session.execute(
                select(Thread)
                .where(Thread.source == PUBLIC_WIDGET_SOURCE, Thread.needs_human.is_(True))
                .order_by(Thread.updated_at.asc())
                .limit(limit)
            )
        ).scalars()
        return ToolResult(
            ok=True,
            data={
                "chats_waiting": out,
                "website_chats_asking_for_a_person": [
                    {"thread_id": t.id, "title": t.title, "since": t.updated_at.isoformat()}
                    for t in website
                ],
                "inbox_url": "/chats/inbox",
            },
        )

    async def _find_contacts(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx)
        stmt = (
            select(ChannelContact, ChannelAccount)
            .join(ChannelAccount, ChannelAccount.id == ChannelContact.account_id)
            .order_by(ChannelContact.updated_at.desc())
        )
        query = str(args.get("query") or "").strip().lstrip("@")
        if query:
            pattern = f"%{query}%"
            stmt = stmt.where(
                or_(
                    ChannelContact.name.ilike(pattern),
                    ChannelContact.username.ilike(pattern),
                    ChannelContact.phone.ilike(pattern),
                    ChannelContact.external_user_id.ilike(pattern),
                )
            )
        if args.get("platform"):
            stmt = stmt.where(ChannelAccount.platform == str(args["platform"]).lower())
        rows = (await session.execute(stmt.limit(min(int(args.get("limit") or 20), 50)))).all()
        last_in = await _last_incoming([c.id for c, _a in rows])
        return ToolResult(
            ok=True,
            data=[
                {
                    "contact_id": c.id,
                    "name": _label(c),
                    "username": c.username,
                    "phone": c.phone,
                    "platform": a.platform,
                    "account": a.name,
                    "blocked": c.is_blocked,
                    "can_message_now": _can_message(a.platform, last_in.get(c.id)),
                }
                for c, a in rows
            ],
        )

    async def _conversation(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        await acting_user(session, ctx)
        contact, account = await _contact(args.get("contact"))
        limit = max(1, min(int(args.get("limit") or 20), 50))
        msgs = list(
            (
                await session.execute(
                    select(ChannelMessage)
                    .where(ChannelMessage.contact_id == contact.id)
                    .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
                    .limit(limit)
                )
            ).scalars()
        )
        linked = await profiles.customer_for_contact(contact.id)
        last_in = (await _last_incoming([contact.id])).get(contact.id)
        return ToolResult(
            ok=True,
            data={
                "contact_id": contact.id,
                "name": _label(contact),
                "platform": account.platform,
                "account": account.name,
                "crm_customer": {"id": linked.id, "name": linked.name} if linked else None,
                "can_reply_now": _can_message(account.platform, last_in),
                "messages": [
                    {
                        "from": "them" if m.direction == "incoming" else "us",
                        "type": m.message_type,
                        "text": m.text[:1000],
                        "at": m.created_at.isoformat(),
                    }
                    for m in reversed(msgs)
                ],
            },
        )

    # ---- Sending (staged, then confirmed) -----------------------------------

    async def _send_message(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("Write the message text first.")
        subject = str(args.get("subject") or "").strip()[:200]
        if args.get("contact") is not None:
            contact, account = await _contact(args["contact"])
            if contact.is_blocked or not account.is_active:
                raise ValueError(f"{_label(contact)} is blocked or their channel is switched off.")
            last_in = (await _last_incoming([contact.id])).get(contact.id)
            if not _can_message(account.platform, last_in):
                raise ValueError(
                    f"{account.platform.title()} only allows replies within 24 hours of "
                    f"{_label(contact)}'s last message. Email them instead if they are a customer."
                )
            recipient = {
                "kind": "channel",
                "platform": account.platform,
                "name": _label(contact),
                "account_id": account.id,
                "contact_id": contact.id,
            }
        elif args.get("customer") is not None:
            customer = await find_customer(session, args["customer"])
            if not customer.email:
                raise ValueError(
                    f"{customer.name} has no email on file. Add it with update_customer, "
                    "or reply on their WhatsApp/Instagram chat."
                )
            await _need_gmail()
            subject = subject or text.split("\n")[0][:80]
            recipient = {
                "kind": "email",
                "name": customer.name,
                "email": customer.email,
                "customer_id": customer.id,
            }
        else:
            raise ValueError("Say who to send to: a chat contact or a customer (for email).")
        return await _stage(ctx, actor.user_id, [recipient], text, subject, [])

    async def _send_broadcast(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("Write the message text first.")
        subject = str(args.get("subject") or "").strip()[:200]
        audience = choice(args.get("audience") or "", ("customers", "contacts", "team"), "audience")
        notes: list[str] = []
        recipients: list[dict[str, Any]] = []
        if audience == "customers":
            await _need_gmail()
            stmt = select(Customer).order_by(Customer.name)
            if args.get("lifecycle_stage"):
                stmt = stmt.where(Customer.lifecycle_stage == str(args["lifecycle_stage"]).lower())
            if args.get("tag"):
                stmt = stmt.where(Customer.tags.ilike(f"%{str(args['tag']).strip()}%"))
            seen: set[str] = set()
            rows = list((await session.execute(stmt)).scalars())
            for cust in rows:
                email = cust.email.strip().lower()
                if email and email not in seen:
                    seen.add(email)
                    recipients.append(
                        {"kind": "email", "name": cust.name, "email": email, "customer_id": cust.id}
                    )
            if len(rows) > len(recipients):
                notes.append(
                    f"{len(rows) - len(recipients)} customers skipped (no email or repeat)."
                )
            subject = subject or text.split("\n")[0][:80]
        elif audience == "contacts":
            contact_stmt = (
                select(ChannelContact, ChannelAccount)
                .join(ChannelAccount, ChannelAccount.id == ChannelContact.account_id)
                .where(ChannelContact.is_blocked.is_(False), ChannelAccount.is_active.is_(True))
            )
            if args.get("platform"):
                contact_stmt = contact_stmt.where(
                    ChannelAccount.platform == str(args["platform"]).lower()
                )
            rows_c = (await session.execute(contact_stmt)).all()
            last_in = await _last_incoming([c.id for c, _a in rows_c])
            outside = 0
            for c, a in rows_c:
                if not _can_message(a.platform, last_in.get(c.id)):
                    outside += 1
                    continue
                recipients.append(
                    {
                        "kind": "channel",
                        "platform": a.platform,
                        "name": _label(c),
                        "account_id": a.id,
                        "contact_id": c.id,
                    }
                )
            if outside:
                notes.append(
                    f"{outside} contacts skipped: WhatsApp/Instagram/Messenger only allow messages "
                    "within 24 hours of their last message. Email customers instead."
                )
        else:
            team = (
                await session.execute(
                    select(User).where(
                        User.is_active.is_(True),
                        User.is_system_bot.is_(False),
                        User.id != actor.user_id,
                    )
                )
            ).scalars()
            recipients = [
                {"kind": "team", "name": u.full_name or u.username, "user_id": u.id} for u in team
            ]
        if not recipients:
            raise ValueError(" ".join(["Nobody to send to.", *notes]))
        return await _stage(ctx, actor.user_id, recipients, text, subject, notes)

    async def _confirm(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
        actor = await acting_user(session, ctx, write=True)
        pending = await cache_get_json(cache, _key(ctx))
        if not pending:
            raise ValueError(
                "Nothing is waiting to be sent (a preview expires after 30 minutes). "
                "Prepare it again with send_message or send_broadcast."
            )
        if args.get("cancel"):
            await cache.delete(_key(ctx))
            return ToolResult(ok=True, data={"cancelled": True})
        if pending["user_id"] != actor.user_id:
            raise ValueError("Only the person who prepared this send can confirm it.")
        if await _last_user_message_id(ctx) <= int(pending["after_message_id"]):
            raise ValueError(
                "Not confirmed yet: show the preview and wait for the user's reply. "
                "Never call confirm_pending_send in the same turn as the preview."
            )
        await cache.delete(_key(ctx))  # before sending: a retry must never send twice
        text, subject = str(pending["text"]), str(pending["subject"])
        recipients: list[dict[str, Any]] = pending["recipients"]
        sent, failures = 0, []
        team_ids = [int(r["user_id"]) for r in recipients if r["kind"] == "team"]
        if team_ids:
            await notifier.notify(
                user_ids=team_ids,
                title=(subject or text)[:200],
                body=text,
                url="/my-day/notifications",
                category="announcement",
            )
            sent += len(team_ids)
        for r in recipients:
            if r["kind"] == "team":
                continue
            body = _personal(text, str(r["name"]))
            try:
                if r["kind"] == "email":
                    await gmail.send_email(
                        OutgoingEmail(to=[str(r["email"])], subject=subject, text=body)
                    )
                    session.add(
                        Activity(
                            customer_id=int(r["customer_id"]),
                            kind="system",
                            body=f"Email sent: {subject}\n{body[:1000]}",
                            created_by_id=actor.user_id,
                        )
                    )
                    await session.commit()
                else:
                    await channels.send_message(
                        account_id=int(r["account_id"]),
                        contact_id=int(r["contact_id"]),
                        text=body,
                        sent_by_id=actor.user_id,
                    )
                sent += 1
            except Exception as exc:
                failures.append({"name": r["name"], "error": str(exc)[:200]})
        return ToolResult(
            ok=True,
            data={"sent": sent, "failed": len(failures), "failures": failures[:10]},
        )

    contact = {"type": "string", "description": "Chat contact id, name, @username or phone"}

    def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required or []}

    specs: list[tuple[str, str, dict[str, Any], Any]] = [
        (
            "list_awaiting_replies",
            "Who is waiting for our reply: WhatsApp/Instagram/Messenger/Telegram chats whose "
            "last message is theirs (oldest wait first) and website chats asking for a person.",
            _obj({"limit": {"type": "integer"}}),
            _awaiting,
        ),
        (
            "find_contacts",
            "Find WhatsApp/Instagram/Messenger/Telegram chat contacts by name, @username or phone.",
            _obj(
                {
                    "query": {"type": "string"},
                    "platform": {
                        "type": "string",
                        "enum": ["whatsapp", "instagram", "facebook", "telegram"],
                    },
                    "limit": {"type": "integer"},
                }
            ),
            _find_contacts,
        ),
        (
            "get_contact_conversation",
            "Read the recent chat with one contact (and the CRM customer it belongs to) "
            "before drafting a reply.",
            _obj({"contact": contact, "limit": {"type": "integer"}}, ["contact"]),
            _conversation,
        ),
        (
            "send_message",
            "Prepare ONE message: a chat reply to `contact`, or an email to a CRM `customer`. "
            "Use {name} for their first name. Nothing is sent until confirm_pending_send.",
            _obj(
                {
                    "contact": contact,
                    "customer": {"type": "string", "description": "Customer id or name (email)"},
                    "text": {"type": "string"},
                    "subject": {"type": "string", "description": "Email subject"},
                },
                ["text"],
            ),
            _send_message,
        ),
        (
            "send_broadcast",
            "Prepare the same message (e.g. festival wishes) for many people: audience "
            "'customers' (email, optional lifecycle_stage/tag), 'contacts' (chat DMs, optional "
            "platform) or 'team' (in-app notification). Use {name} for first names. "
            "Nothing is sent until confirm_pending_send.",
            _obj(
                {
                    "audience": {"type": "string", "enum": ["customers", "contacts", "team"]},
                    "text": {"type": "string"},
                    "subject": {"type": "string"},
                    "lifecycle_stage": {"type": "string"},
                    "tag": {"type": "string"},
                    "platform": {
                        "type": "string",
                        "enum": ["whatsapp", "instagram", "facebook", "telegram"],
                    },
                },
                ["audience", "text"],
            ),
            _send_broadcast,
        ),
        (
            "confirm_pending_send",
            "Send the prepared message(s) ONLY after the user explicitly said yes to the "
            "preview in a new message; cancel=true drops it instead.",
            _obj({"cancel": {"type": "boolean"}}),
            _confirm,
        ),
    ]
    for name, desc, schema, fn in specs:
        registry.register(
            FunctionalAgentTool(name=name, description=desc, parameters_schema=schema, handler=fn)
        )
