"""Unified inbox aggregation & website live-chat handoff service."""

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.realtime import RealtimeEvent, RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.channels.repositories.channel_repository import ChannelMessageRepository
from app.modules.channels.services.overview_service import build_awaiting_queue
from app.modules.cms.repositories.cms_repository import SiteSettingsRepository
from app.modules.cms.services.knowledge_sync import CmsKnowledgeSyncService
from app.modules.conversations.exceptions import ConversationNotFoundError, HandoffStateError
from app.modules.crm.models.crm_models import Customer, Opportunity
from app.modules.hello_guy_ai.models.ai_models import Document, KnowledgeBase, Message, Thread
from app.modules.hello_guy_ai.repositories.ai_repository import LLMModelRepository
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.shared.mixins import utc_now

PUBLIC_WIDGET_SOURCE = "public_widget"
DEMO_THREAD_PREFIX = "Demo · "  # staff "Try Website Chat" threads, never real visitors

_VISITOR_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_VISITOR_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{8,18}\d)")
_VISITOR_IG_RE = re.compile(r"(?:^|[\s,(])@([a-zA-Z0-9._]{2,30})\b")


def extract_visitor_contact(text: str) -> dict[str, str]:
    """Extract email, WhatsApp/phone, and Instagram handle from a visitor message."""
    raw = str(text or "")
    email_match = _VISITOR_EMAIL_RE.search(raw)
    email = email_match.group(0).strip().lower() if email_match else ""
    without_email = _VISITOR_EMAIL_RE.sub(" ", raw)

    phone = ""
    for m in _VISITOR_PHONE_RE.finditer(without_email):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 15:
            candidate = m.group(0).strip()
            phone = candidate if candidate.startswith("+") else digits
            break

    ig_match = _VISITOR_IG_RE.search(without_email)
    instagram_username = ig_match.group(1).strip().lstrip("@") if ig_match else ""
    return {"email": email, "phone": phone, "instagram_username": instagram_username}


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def filter_contacts(
    people: list[dict[str, Any]], *, q: str = "", source: str = "", waiting: bool = False
) -> list[dict[str, Any]]:
    """Search name / phone / username / channel account, one source, or only those waiting."""
    needle = q.strip().lower().lstrip("@")
    return [
        p
        for p in people
        if (not source or p["source"] == source)
        and (not waiting or p["waiting"])
        and (not needle or any(needle in str(p[k]).lower() for k in ("name", "detail", "account")))
    ]


class ConversationsService:
    """Aggregates AI website chats & external channels into one inbox and handles handoffs."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        session: AsyncSession,
        realtime: RealtimeHub,
    ) -> None:
        self._uow = uow
        self._session = session
        self._realtime = realtime

    async def list_contacts(self, *, show_all: bool = False) -> list[dict[str, Any]]:
        """Everyone who really reached out, latest activity first.

        A chat contact counts once they have messaged us themselves (not only commented on a
        post, not blocked); a website visitor counts once their chat became a lead. Staff demo
        chats never count. `show_all` brings commenters and blocked contacts back.
        """
        # shortcut: builds the whole list in Python; add SQL paging past ~5,000 contacts.
        direct = ChannelMessage.message_type != "comment"
        last_text = (
            select(ChannelMessage.text)
            .where(ChannelMessage.contact_id == ChannelContact.id, direct)
            .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
            .limit(1)
            .correlate(ChannelContact)
            .scalar_subquery()
        )
        rows = (
            await self._session.execute(
                select(
                    ChannelContact,
                    ChannelAccount,
                    func.count(ChannelMessage.id),
                    func.count(case(((ChannelMessage.direction == "incoming") & direct, 1))),
                    func.min(ChannelMessage.created_at),
                    func.max(ChannelMessage.created_at),
                    last_text,
                )
                .join(ChannelAccount, ChannelAccount.id == ChannelContact.account_id)
                .outerjoin(ChannelMessage, ChannelMessage.contact_id == ChannelContact.id)
                .group_by(ChannelContact.id, ChannelAccount.id)
            )
        ).all()
        # Same "waiting for a reply" rule and wait time as the Chats dashboard.
        waiting = {
            int(w["contact_id"]): w
            for w in build_awaiting_queue(
                await ChannelMessageRepository(self._session).list_recent_non_comment_rows(),
                {r[0].id: r[0] for r in rows},
                {r[1].id: r[1] for r in rows},
                utc_now(),
            )
        }
        people: list[dict[str, Any]] = []
        for contact, account, total, from_them, first_at, last_at, last_msg in rows:
            if not show_all and (contact.is_blocked or not from_them):
                continue
            wait = waiting.get(contact.id)
            people.append(
                {
                    "kind": "contact",
                    "id": contact.id,
                    "name": contact.name
                    or contact.username
                    or contact.phone
                    or contact.external_user_id,
                    "detail": f"@{contact.username}"
                    if contact.username
                    else contact.phone or contact.external_user_id,
                    "source": "facebook" if account.platform == "messenger" else account.platform,
                    "account": account.name,
                    "messages": int(total),
                    "from_them": int(from_them),
                    "first_at": first_at or contact.created_at,
                    "last_at": last_at or contact.updated_at,
                    "last_message": last_msg or "",
                    "waiting": wait["wait_label"] if wait else "",
                    "urgent": bool(wait and wait["urgency"] == "urgent"),
                    "blocked": contact.is_blocked,
                    "only_commented": not from_them,
                    "chat_url": f"/chats/inbox?kind=contact&selected_id={contact.id}",
                    "customer": None,
                }
            )

        user_msgs = (
            select(func.count(Message.id))
            .where(Message.thread_id == Thread.id, Message.role == "user")
            .correlate(Thread)
            .scalar_subquery()
        )
        leads = (
            await self._session.execute(
                select(Opportunity, Customer, Thread, user_msgs)
                .join(Thread, Thread.id == Opportunity.thread_id)
                .join(Customer, Customer.id == Opportunity.customer_id)
                .where(
                    Thread.source == PUBLIC_WIDGET_SOURCE,
                    Thread.title.not_like(f"{DEMO_THREAD_PREFIX}%"),
                )
                .order_by(Thread.updated_at.desc())
            )
        ).all()
        seen: set[int] = set()
        for opp, customer, thread, count in leads:
            if customer.id in seen:  # one row per person, their latest website chat
                continue
            seen.add(customer.id)
            people.append(
                {
                    "kind": "website",
                    "id": thread.id,
                    "name": customer.name,
                    "detail": customer.email or customer.phone,
                    "source": "website",
                    "account": "Website chat",
                    "messages": int(count or 0),
                    "from_them": int(count or 0),
                    "first_at": thread.created_at,
                    "last_at": thread.updated_at,
                    "last_message": opp.title,
                    "waiting": "Asked for a person" if thread.needs_human else "",
                    "urgent": False,
                    "blocked": False,
                    "only_commented": False,
                    "chat_url": f"/chats/inbox?kind=chat&selected_id={thread.id}",
                    "customer": customer,
                }
            )
        people.sort(key=lambda p: _aware(p["last_at"]), reverse=True)
        return people

    async def capture_visitor_contact(
        self, thread: Thread, content: str, *, opportunities: Any
    ) -> None:
        """Auto-save or update a CRM lead when a website visitor shares WA, IG, or Email."""
        if thread.title.startswith(DEMO_THREAD_PREFIX):
            return
        extracted = extract_visitor_contact(content)
        email = extracted["email"]
        phone = extracted["phone"]
        ig = extracted["instagram_username"]
        if not (email or phone or ig):
            return

        existing_opp = (
            await self._session.execute(
                select(Opportunity)
                .where(Opportunity.thread_id == thread.id)
                .order_by(Opportunity.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_opp is not None:
            cust = await self._session.get(Customer, existing_opp.customer_id)
            if cust is not None:
                if email and not cust.email:
                    cust.email = email[:254]
                if phone and not cust.phone:
                    cust.phone = phone[:40]
                if ig and not cust.instagram_username:
                    cust.instagram_username = ig[:80]
                await self._uow.commit()
            return

        visitor_name = (thread.title or "Website Visitor").strip()[:160]
        await opportunities.create_lead_and_opportunity(
            customer_name=visitor_name,
            title=f"Website Chat · {visitor_name}",
            email=email,
            phone=phone,
            instagram_username=ig,
            source="website_chat",
            thread_id=thread.id,
            allow_backfill=False,
        )

    async def list_unified_inbox(self, *, limit: int = 50) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []

        # Customer conversations only (Django bot_threads): staff's own AI chats stay private.
        last_ai = (
            select(Message.content)
            .where(
                Message.thread_id == Thread.id,
                Message.role.in_(("user", "assistant")),
                Message.content != "",
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(1)
            .correlate(Thread)
            .scalar_subquery()
        )
        ai_rows = (
            await self._session.execute(
                select(Thread, last_ai)
                .where(Thread.source == PUBLIC_WIDGET_SOURCE)
                .order_by(Thread.updated_at.desc())
                .limit(limit)
            )
        ).all()
        for t, last_ai_msg in ai_rows:
            items.append(
                {
                    "id": t.id,
                    "source": "website",
                    "title": t.title,
                    "last_message": (last_ai_msg or "").strip(),
                    "agent_id": t.agent_id,
                    "needs_human": t.needs_human,
                    "human_mode": t.human_mode,
                    "handled_by_id": t.handled_by_id,
                    "updated_at": t.updated_at,
                }
            )

        # Latest message text per contact in the same query (no per-contact lookup).
        last_text = (
            select(ChannelMessage.text)
            .where(ChannelMessage.contact_id == ChannelContact.id)
            .order_by(ChannelMessage.created_at.desc(), ChannelMessage.id.desc())
            .limit(1)
            .correlate(ChannelContact)
            .scalar_subquery()
        )
        contacts = (
            await self._session.execute(
                select(ChannelContact, ChannelAccount, last_text)
                .join(ChannelAccount, ChannelContact.account_id == ChannelAccount.id)
                .order_by(ChannelContact.updated_at.desc())
                .limit(limit)
            )
        ).all()
        for contact, account, last_msg in contacts:
            items.append(
                {
                    "id": f"channel:{contact.id}",
                    "source": account.platform,
                    "title": contact.name or contact.username or contact.external_user_id,
                    "account_id": account.id,
                    "account_name": account.name,
                    "contact_id": contact.id,
                    "last_message": last_msg or "",
                    "needs_human": False,
                    "human_mode": not account.ai_auto_reply,
                    "updated_at": contact.updated_at,
                }
            )

        def _sort_key(item: dict[str, Any]) -> float:
            dt: datetime | None = item.get("updated_at")
            return dt.timestamp() if dt is not None else 0.0

        items.sort(key=_sort_key, reverse=True)
        return items[:limit]

    async def get_website_thread(self, thread_id: str) -> Thread:
        """A website-widget thread; any other thread (staff AI chats) is reported as missing."""
        thread = await self._session.get(Thread, thread_id)
        if thread is None or thread.source != PUBLIC_WIDGET_SOURCE:
            raise ConversationNotFoundError(f"Thread '{thread_id}' not found.")
        return thread

    async def visitor_transcript(self, thread_id: str) -> list[Message]:
        """What the visitor and the bot/team said; tool and system rows never leave the server."""
        await self.get_website_thread(thread_id)
        stmt = (
            select(Message)
            .where(
                Message.thread_id == thread_id,
                Message.role.in_(("user", "assistant")),
                Message.content != "",
            )
            .order_by(Message.created_at, Message.id)
            .limit(500)
        )
        rows = list((await self._session.execute(stmt)).scalars().all())
        return [m for m in rows if (m.content or "").strip()]

    async def website_bot_status(self) -> dict[str, Any]:
        """What decides a visitor's reply: AI switch, site setting, chat model, public knowledge."""
        site = await SiteSettingsRepository(self._session).get_singleton()
        model = await LLMModelRepository(self._session).get_default_chat_model()
        docs = await self._session.scalar(
            select(func.count(Document.id))
            .join(KnowledgeBase, Document.knowledge_base_id == KnowledgeBase.id)
            .where(KnowledgeBase.slug == CmsKnowledgeSyncService.KB_SLUG)
        )
        return {
            "ai_enabled": await is_ai_enabled(self._session),
            "ai_replies": site.chat_ai_replies,
            "model": model.name if model else "",
            "knowledge_docs": int(docs or 0),
        }

    async def run_trace(self, run_id: str) -> list[dict[str, str]]:
        """Tools one bot run called, each with its arguments and a short result (staff demo)."""
        stmt = select(Message).where(Message.run_id == run_id).order_by(Message.id)
        rows = list((await self._session.execute(stmt)).scalars().all())
        results = {m.tool_call_id: m.content for m in rows if m.role == "tool"}
        return [
            {
                "tool": str(call.get("function", {}).get("name", "")),
                "args": str(call.get("function", {}).get("arguments", "")),
                "result": results.get(str(call.get("id", "")), "")[:800],
            }
            for m in rows
            for call in m.tool_calls_json or []
        ]

    async def queue_visitor_message(self, thread: Thread, content: str) -> Message:
        """Store a visitor message the AI will not answer and tell the team (Django signal)."""
        msg = Message(thread_id=thread.id, role="user", content=content.strip())
        self._session.add(msg)
        thread.updated_at = utc_now()  # surfaces the chat at the top of the inbox
        await self._uow.commit()
        await self._realtime.publish(
            "inbox:global",
            RealtimeEvent(
                event_type="conversation.visitor_message",
                payload={
                    "thread_id": thread.id,
                    "handled_by_id": thread.handled_by_id,
                    "content": msg.content[:300],
                },
            ),
        )
        return msg

    async def request_human(self, thread_id: str) -> Thread:
        thread = await self.get_website_thread(thread_id)
        thread.needs_human = True
        thread.human_mode = True
        await self._uow.commit()
        await self._realtime.publish(
            "inbox:global",
            RealtimeEvent(
                event_type="conversation.handoff_requested",
                payload={"thread_id": thread.id, "title": thread.title},
            ),
        )
        return thread

    @staticmethod
    def _ensure_not_owned_by_other(thread: Thread, actor: AuthenticatedPrincipal) -> None:
        """One human owns a chat at a time; only Admins may take it over from a colleague."""
        owner = thread.handled_by_id
        if (
            thread.human_mode
            and owner is not None
            and owner != actor.user_id
            and actor.role != UserRole.ADMIN
        ):
            raise HandoffStateError("Another team member is already handling this chat.")

    async def take_over(self, thread_id: str, actor: AuthenticatedPrincipal) -> Thread:
        thread = await self.get_website_thread(thread_id)
        self._ensure_not_owned_by_other(thread, actor)
        thread.human_mode = True
        thread.needs_human = False
        thread.handled_by_id = actor.user_id
        await self._uow.commit()
        return thread

    async def release(self, thread_id: str, actor: AuthenticatedPrincipal) -> Thread:
        thread = await self.get_website_thread(thread_id)
        self._ensure_not_owned_by_other(thread, actor)
        thread.human_mode = False
        thread.needs_human = False
        thread.handled_by_id = None
        await self._uow.commit()
        return thread

    async def reply_as_human(
        self, *, thread_id: str, body: str, actor: AuthenticatedPrincipal
    ) -> Message:
        thread = await self.get_website_thread(thread_id)
        self._ensure_not_owned_by_other(thread, actor)
        thread.human_mode = True
        thread.needs_human = False
        thread.handled_by_id = actor.user_id
        msg = Message(
            thread_id=thread.id,
            role="assistant",
            content=body.strip(),
            name=actor.username,
        )
        self._session.add(msg)
        await self._uow.commit()
        await self._realtime.publish(
            f"public_chat:{thread.id}",
            RealtimeEvent(
                event_type="chat.human_reply",
                payload={"thread_id": thread.id, "content": msg.content, "sender": actor.username},
            ),
        )
        return msg
