"""Unified inbox aggregation & website live-chat handoff service."""

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.core.realtime import RealtimeEvent, RealtimeHub
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.conversations.exceptions import ConversationNotFoundError, HandoffStateError
from app.modules.hello_guy_ai.models.ai_models import Message, Thread
from app.shared.mixins import utc_now

PUBLIC_WIDGET_SOURCE = "public_widget"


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
