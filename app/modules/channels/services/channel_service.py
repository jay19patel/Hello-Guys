"""Omnichannel messaging, Auto-DM comment matching, and AI auto-reply approval service."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import structlog

from app.core.base_service import BaseService
from app.core.exceptions import AppError, NotFoundError, ValidationError
from app.core.realtime import RealtimeEvent, RealtimeHub
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.channels.exceptions import (
    ApprovalStateConflictError,
    ChannelAccountNotFoundError,
    ChannelDeliveryError,
    ContactBlockedError,
    ContactNotFoundError,
)
from app.modules.channels.models.channel_models import (
    AutoReplyRule,
    ChannelAccount,
    ChannelContact,
    ChannelGlobalConfig,
    ChannelMessage,
    PendingAIReply,
)
from app.modules.channels.providers.senders import ChannelSender
from app.modules.channels.repositories.channel_repository import (
    AutoReplyRepository,
    ChannelAccountRepository,
    ChannelConfigRepository,
    ChannelContactRepository,
    ChannelMessageRepository,
    PendingAIReplyRepository,
)
from app.modules.channels.services.meta_inspector import (
    InstagramMediaPage,
    InstagramProfileData,
    MetaChannelInspector,
    TokenVerifyResult,
)
from app.modules.channels.services.overview_service import (
    assemble_overview_payload,
    normalize_days,
)
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.modules.webhooks_gateway.providers.adapters import NormalizedWebhookEvent
from app.shared.mixins import utc_now

_log = structlog.get_logger(__name__)
# Delivery receipts only move forward (Django _WA_STATUS_RANK).
_STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3, "failed": 3}
# Platform text limits: IG/FB 1000 chars, WhatsApp/Telegram/Google Chat 4096, Email 20000.
_MAX_TEXT = {"whatsapp": 4096, "telegram": 4096, "email": 20000, "google_chat": 4096}
_STALE_TOKEN_AGE = timedelta(hours=12)


def _normalize_platform(platform: str) -> str:
    clean = platform.lower().strip()
    aliases = {"messenger": "facebook", "gmail": "email", "gchat": "google_chat"}
    return aliases.get(clean, clean)


def _parse_keywords(raw: list[str] | str) -> list[str]:
    if isinstance(raw, list):
        return [str(k).strip() for k in raw if str(k).strip()]
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


class ChannelService(BaseService):
    """Handles channel accounts, inbound webhooks, Auto-DM, outbound delivery & AI approvals."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        configs: ChannelConfigRepository,
        accounts: ChannelAccountRepository,
        contacts: ChannelContactRepository,
        messages: ChannelMessageRepository,
        pending: PendingAIReplyRepository,
        autorules: AutoReplyRepository,
        senders: dict[str, ChannelSender],
        cipher: CipherService,
        realtime: RealtimeHub,
        inspector: MetaChannelInspector | None = None,
    ) -> None:
        self._uow = uow
        self._configs = configs
        self._accounts = accounts
        self._contacts = contacts
        self._messages = messages
        self._pending = pending
        self._autorules = autorules
        self._senders = senders
        self._cipher = cipher
        self._realtime = realtime
        self._inspector = inspector

    async def get_global_config(self) -> ChannelGlobalConfig:
        cfg = await self._configs.get_singleton()
        await self._uow.commit()
        return cfg

    async def update_global_config(
        self,
        *,
        app_name: str | None = None,
        verify_token: str | None = None,
        app_secret: str | None = None,
        graph_api_version: str | None = None,
    ) -> ChannelGlobalConfig:
        cfg = await self._configs.get_singleton()
        if app_name is not None:
            cfg.app_name = app_name
        if verify_token is not None:
            cfg.verify_token = verify_token
        if app_secret:
            cfg.app_secret_encrypted = self._cipher.encrypt(app_secret.strip())
        if graph_api_version is not None:
            cfg.graph_api_version = graph_api_version
        await self._uow.commit()
        return cfg

    async def create_account(
        self,
        *,
        platform: str,
        name: str,
        external_account_id: str,
        access_token: str,
        verify_token: str = "",
        webhook_secret: str = "",
        ai_auto_reply: bool = False,
        ai_require_approval: bool = True,
        agent_id: str = "website_assistant",
    ) -> ChannelAccount:
        acct = ChannelAccount(
            platform=_normalize_platform(platform),
            name=name.strip(),
            external_account_id=external_account_id.strip(),
            access_token_encrypted=(
                self._cipher.encrypt(access_token.strip()) if access_token else ""
            ),
            verify_token=verify_token.strip(),
            webhook_secret_encrypted=(
                self._cipher.encrypt(webhook_secret.strip()) if webhook_secret else ""
            ),
            ai_auto_reply=ai_auto_reply,
            ai_require_approval=ai_require_approval,
            agent_id=agent_id,
        )
        await self._accounts.add(acct)
        await self._uow.commit()
        return acct

    async def _ensure_google_channel_account(
        self, *, platform: str, name: str, external_account_id: str
    ) -> tuple[ChannelAccount, bool]:
        acct = await self._accounts.get_by_external(platform, external_account_id)
        if acct is not None:
            acct.token_is_valid = True
            acct.token_error = ""
            acct.token_checked_at = utc_now()
            return acct, False
        acct = ChannelAccount(
            platform=platform,
            name=name,
            external_account_id=external_account_id,
            is_active=True,
            token_is_valid=True,
            token_checked_at=utc_now(),
        )
        await self._accounts.add(acct)
        await self._uow.session.flush()
        return acct, True

    async def sync_from_google(
        self,
        *,
        google_email: str,
        google_chat: Any = None,
    ) -> dict[str, Any]:
        """Auto-create/sync Gmail (email) and Google Chat channels from the user's Google Login."""
        clean_email = google_email.strip().lower()
        if not clean_email:
            raise ValidationError("No Google account is connected yet.")

        email_acct, email_created = await self._ensure_google_channel_account(
            platform="email",
            name=f"Gmail ({clean_email})",
            external_account_id=clean_email,
        )
        chat_acct, chat_created = await self._ensure_google_channel_account(
            platform="google_chat",
            name=f"Google Chat ({clean_email})",
            external_account_id=clean_email,
        )

        synced_messages = 0
        if google_chat is not None:
            from app.modules.google_workspace.services.chat_service import (
                CHAT_MESSAGES_READ_SCOPE,
                CHAT_SPACES_READ_SCOPE,
            )

            if await google_chat.has_scope(CHAT_SPACES_READ_SCOPE):
                spaces = await google_chat.list_spaces(page_size=20)
                can_read_msgs = await google_chat.has_scope(CHAT_MESSAGES_READ_SCOPE)
                for sp in spaces:
                    space_name = str(sp.get("name") or "").strip()
                    if not space_name:
                        continue
                    display = str(sp.get("displayName") or space_name).strip()
                    contact = await self._contacts.get_or_create(
                        account_id=chat_acct.id,
                        external_user_id=space_name,
                        name=display,
                    )
                    if not can_read_msgs:
                        continue
                    for m in await google_chat.list_messages(space_name, page_size=15):
                        msg_name = str(m.get("name") or "").strip()
                        text = str(m.get("text") or m.get("argumentText") or "").strip()
                        if not msg_name or not text:
                            continue
                        sender_email = str((m.get("sender") or {}).get("name") or "")
                        direction = "outgoing" if sender_email.endswith(clean_email) else "incoming"
                        _, created = await self._messages.create_once(
                            ChannelMessage(
                                account_id=chat_acct.id,
                                contact_id=contact.id,
                                external_message_id=msg_name,
                                direction=direction,
                                message_type="text",
                                text=text,
                                status="delivered" if direction == "incoming" else "sent",
                                raw_payload_json=m,
                            )
                        )
                        if created:
                            synced_messages += 1
                            contact.updated_at = utc_now()

        await self._uow.commit()
        return {
            "email_account_id": email_acct.id,
            "chat_account_id": chat_acct.id,
            "created_accounts": int(email_created) + int(chat_created),
            "synced_messages": synced_messages,
        }

    async def handle_normalized_event(self, event: NormalizedWebhookEvent) -> None:
        """Persist incoming channel message, delivery status, or evaluate Auto-DM comment rule."""
        account = await self._accounts.get_by_external(event.platform, event.external_account_id)
        if account is None and event.external_account_id:
            account = await self._accounts.get_by_external(event.platform, "default")
        if account is None:
            return

        if event.event_kind == "channel.status":
            await self._apply_delivery_status(event)
        elif event.event_kind == "channel.message":
            await self._handle_incoming_message(account, event)
        elif event.event_kind == "channel.comment":
            await self._handle_comment(account, event)
        await self._uow.commit()

    async def _apply_delivery_status(self, event: NormalizedWebhookEvent) -> None:
        """WhatsApp sent/delivered/read/failed receipts; never move a status backwards."""
        new_status = event.text
        if new_status not in _STATUS_RANK or not event.external_event_id:
            return
        msg = await self._messages.get_by_external_id(event.external_event_id)
        if msg is None or _STATUS_RANK[new_status] < _STATUS_RANK.get(msg.status, 0):
            return
        msg.status = new_status
        if new_status == "failed" and event.raw_payload.get("errors"):
            msg.raw_payload_json = {
                **(msg.raw_payload_json or {}),
                "status_errors": event.raw_payload["errors"],
            }

    async def _handle_incoming_message(
        self, account: ChannelAccount, event: NormalizedWebhookEvent
    ) -> None:
        contact = await self._contacts.get_or_create(
            account_id=account.id,
            external_user_id=event.external_user_id,
            name=event.sender_name,
        )
        if account.platform == "email" and "@" in event.external_user_id and not contact.email:
            contact.email = event.external_user_id.strip()[:254]
        if contact.is_blocked:
            return
        msg, created = await self._messages.create_once(
            ChannelMessage(
                account_id=account.id,
                contact_id=contact.id,
                external_message_id=event.external_event_id or uuid4().hex,
                direction="incoming",
                message_type=event.message_type,
                text=event.text,
                status="delivered",
                raw_payload_json=event.raw_payload,
            )
        )
        if not created:
            return
        contact.updated_at = utc_now()  # inbox is ordered by latest activity

        await self._realtime.publish(
            "inbox:global",
            RealtimeEvent(
                event_type="channel.message.received",
                payload={
                    "account_id": account.id,
                    "platform": account.platform,
                    "contact_id": contact.id,
                    "message_id": msg.id,
                    "text": msg.text,
                },
            ),
        )

        # Media, reactions and locations get no AI reply (nothing to answer), as in Django.
        if (
            account.ai_auto_reply
            and msg.message_type == "text"
            and msg.text.strip()
            and await is_ai_enabled(self._uow.session)
        ):
            draft = (
                f"Thanks for reaching out on {account.platform}! "
                f"Our team received: '{msg.text[:120]}'"
            )
            if account.ai_require_approval:
                await self._pending.add(
                    PendingAIReply(
                        account_id=account.id,
                        contact_id=contact.id,
                        inbound_message_id=msg.id,
                        suggested_text=draft,
                        status="pending",
                    )
                )
            else:
                try:
                    await self.send_message(
                        account_id=account.id, contact_id=contact.id, text=draft, commit=False
                    )
                except AppError as exc:  # keep the inbound message even if the reply fails
                    _log.warning(
                        "auto_reply_delivery_failed", account_id=account.id, error=str(exc)
                    )

    async def _handle_comment(self, account: ChannelAccount, event: NormalizedWebhookEvent) -> None:
        """Save the comment, then send the post's Auto-DM as a Private Reply (Django AutoDM)."""
        if not event.external_event_id or not event.external_user_id:
            return
        contact = await self._contacts.get_or_create(
            account_id=account.id,
            external_user_id=event.external_user_id,
            name=event.sender_name,
            username=event.sender_name,
        )
        _comment, created = await self._messages.create_once(
            ChannelMessage(
                account_id=account.id,
                contact_id=contact.id,
                external_message_id=event.external_event_id,
                direction="incoming",
                message_type="comment",
                text=event.text,
                status="delivered",
                raw_payload_json=event.raw_payload,
            )
        )
        if not created:
            return  # Meta re-delivered the same comment
        contact.updated_at = utc_now()
        if contact.is_blocked:
            return

        rules = await self._autorules.list_active_for_account(account.id)
        # A post's own rule wins over the account-wide default (media_id == "").
        own = [r for r in rules if r.media_id and r.media_id == event.media_id]
        candidates = own or [r for r in rules if not r.media_id]
        if not candidates:
            return
        rule = candidates[0]
        lower_text = event.text.lower()
        if rule.keywords_json and not any(kw.lower() in lower_text for kw in rule.keywords_json):
            return
        # One Auto-DM per user per post, however many times they comment.
        trigger_id = f"autodm:{account.id}:{event.media_id}:{event.external_user_id}"
        if not await self._autorules.record_log_once(
            rule_id=rule.id,
            external_trigger_id=trigger_id,
            status="sent",
            account_id=account.id,
            contact_id=contact.id,
            media_id=event.media_id,
            comment_text=event.text,
        ):
            return
        try:
            await self.send_message(
                account_id=account.id,
                contact_id=contact.id,
                text=rule.reply_text,
                comment_id=event.external_event_id,
                commit=False,
            )
            if (
                rule.public_reply
                and account.platform == "instagram"
                and self._inspector is not None
            ):
                token, _ = self._decrypt_token_safe(account)
                cfg = await self._configs.get_singleton()
                await self._inspector.post_instagram_public_reply(
                    access_token=token,
                    graph_version=cfg.graph_api_version,
                    comment_id=event.external_event_id,
                    message=rule.public_reply,
                )
        except AppError as exc:
            await self._autorules.release_log(trigger_id)  # let the user's next comment retry
            _log.warning("autorule_dm_delivery_failed", rule_id=rule.id, error=str(exc))

    async def send_message(
        self,
        *,
        account_id: int,
        contact_id: int,
        text: str,
        sent_by_id: int | None = None,
        comment_id: str = "",
        commit: bool = True,
    ) -> ChannelMessage:
        account = await self._accounts.get_by_id(account_id)
        if account is None:
            raise ChannelAccountNotFoundError(f"ChannelAccount {account_id} not found.")
        contact = await self._contacts.get_by_id(contact_id)
        if contact is None or contact.account_id != account.id:
            raise ContactNotFoundError(f"Contact {contact_id} not found for account {account_id}.")
        if contact.is_blocked:
            raise ContactBlockedError("Contact is blocked.")
        max_len = _MAX_TEXT.get(account.platform, 1000)
        if len(text) > max_len:
            raise ValidationError(
                f"Message is too long for {account.platform} (max {max_len} characters).",
                code="channels.message_too_long",
            )

        sender = self._senders.get(account.platform)
        if sender is None:
            raise ChannelDeliveryError(f"No sender registered for platform '{account.platform}'.")

        token = (
            self._cipher.decrypt(account.access_token_encrypted)
            if account.access_token_encrypted
            else ""
        )
        res = await sender.send_text(
            account=account, access_token=token, contact=contact, text=text, comment_id=comment_id
        )
        msg = ChannelMessage(
            account_id=account.id,
            contact_id=contact.id,
            sent_by_id=sent_by_id,
            external_message_id=res.external_message_id or f"out_{uuid4().hex}",
            direction="outgoing",
            text=text,
            status="sent",
        )
        await self._messages.add(msg)
        contact.updated_at = utc_now()
        if commit:
            await self._uow.commit()
        return msg

    async def resolve_pending_reply(
        self,
        *,
        pending_id: int,
        decision: str,
        edited_text: str | None,
        actor_id: int,
    ) -> PendingAIReply:
        item = await self._pending.claim_for_sending(pending_id)
        if item is None:
            raise ApprovalStateConflictError(
                f"PendingAIReply {pending_id} is already processed or missing."
            )
        item.reviewed_by_id = actor_id
        if decision == "reject":
            item.status = "rejected"
            await self._uow.commit()
            return item

        final_text = (
            edited_text.strip() if edited_text and edited_text.strip() else item.suggested_text
        )
        item.suggested_text = final_text
        try:
            await self.send_message(
                account_id=item.account_id,
                contact_id=item.contact_id,
                text=final_text,
                sent_by_id=actor_id,
                commit=False,
            )
            item.status = "approved"
            item.error_message = ""
        except Exception as exc:
            item.status = "failed"
            item.error_message = str(exc)
        await self._uow.commit()
        return item

    async def create_autorule(
        self,
        *,
        account_id: int,
        name: str,
        media_id: str,
        keywords: list[str],
        reply_text: str,
    ) -> AutoReplyRule:
        acct = await self._accounts.get_by_id(account_id)
        if acct is None:
            raise ChannelAccountNotFoundError(f"ChannelAccount {account_id} not found.")
        rule = AutoReplyRule(
            account_id=account_id,
            name=name.strip(),
            media_id=media_id.strip(),
            keywords_json=keywords,
            reply_text=reply_text.strip(),
        )
        await self._autorules.add(rule)
        await self._uow.commit()
        return rule

    async def list_accounts(self) -> list[ChannelAccount]:
        return list(await self._accounts.list(limit=100))

    async def list_contacts(self) -> list[ChannelContact]:
        return list(await self._contacts.list(limit=100))

    async def list_contact_messages(self, contact_id: int) -> list[ChannelMessage]:
        if await self._contacts.get_by_id(contact_id) is None:
            raise NotFoundError(
                f"Contact {contact_id} not found.", code="channels.contact_not_found"
            )
        return list(await self._messages.list_for_contact(contact_id))

    async def list_pending_approvals(self) -> list[PendingAIReply]:
        return list(await self._pending.list(limit=100))

    async def list_autorules(self) -> list[AutoReplyRule]:
        return list(await self._autorules.list(limit=100))

    def _decrypt_token_safe(self, account: ChannelAccount) -> tuple[str, str]:
        """Decrypt account access token without crashing detail pages on rotated keys."""
        if not account.access_token_encrypted:
            return "", ""
        try:
            return self._cipher.decrypt(account.access_token_encrypted), ""
        except ValidationError:
            return (
                "",
                "Saved access token cannot be decrypted. Save a fresh token in Edit Credentials.",
            )

    async def get_account(self, account_id: int) -> ChannelAccount:
        """Fetch one ChannelAccount by ID or raise ChannelAccountNotFoundError."""
        acct = await self._accounts.get_by_id(account_id)
        if acct is None:
            raise ChannelAccountNotFoundError(f"ChannelAccount {account_id} not found.")
        return acct

    async def list_account_summaries(self) -> dict[int, dict[str, int]]:
        """Return per-account contact and message counts for /channels?tab=accounts."""
        return await self._accounts.get_all_account_counts()

    async def _load_website_overview_data(
        self, prev_start: datetime
    ) -> tuple[list[tuple[str, datetime]], list[dict[str, Any]]]:
        """Load public website chat message timestamps and recent session summaries."""
        from sqlalchemy import func, select

        from app.modules.crm.models.crm_models import Customer, Opportunity
        from app.modules.hello_guy_ai.models.ai_models import Message, Thread

        session = self._uow.session
        demo_prefix = "Demo · %"
        msg_stmt = (
            select(Message.role, Message.created_at)
            .join(Thread, Thread.id == Message.thread_id)
            .where(
                Thread.source == "public_widget",
                Thread.title.not_like(demo_prefix),
                Message.role.in_(("user", "assistant")),
                Message.created_at >= prev_start,
            )
        )
        ws_msg_rows = [
            (str(role), created_at) for role, created_at in (await session.execute(msg_stmt)).all()
        ]

        msg_count_sq = (
            select(func.count(Message.id))
            .where(Message.thread_id == Thread.id, Message.role.in_(("user", "assistant")))
            .correlate(Thread)
            .scalar_subquery()
        )
        last_msg_sq = (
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
        thread_rows = (
            await session.execute(
                select(Thread, msg_count_sq, last_msg_sq)
                .where(Thread.source == "public_widget", Thread.title.not_like(demo_prefix))
                .order_by(Thread.updated_at.desc())
                .limit(50)
            )
        ).all()

        thread_ids = [t.id for t, _cnt, _last in thread_rows]
        leads_by_thread: dict[str, tuple[Opportunity, Customer]] = {}
        if thread_ids:
            lead_rows = (
                await session.execute(
                    select(Opportunity, Customer)
                    .join(Customer, Customer.id == Opportunity.customer_id)
                    .where(Opportunity.thread_id.in_(thread_ids))
                    .order_by(Opportunity.id.desc())
                )
            ).all()
            for opp, cust in lead_rows:
                leads_by_thread.setdefault(opp.thread_id, (opp, cust))

        sessions: list[dict[str, Any]] = []
        for t, cnt, last_msg in thread_rows:
            lead = leads_by_thread.get(t.id)
            cust = lead[1] if lead else None
            sessions.append(
                {
                    "id": t.id,
                    "title": cust.name if cust else (t.title or "Website Visitor"),
                    "customer_id": cust.id if cust else None,
                    "email": cust.email if cust else "",
                    "phone": cust.phone if cust else "",
                    "instagram_username": cust.instagram_username if cust else "",
                    "needs_human": t.needs_human,
                    "human_mode": t.human_mode,
                    "msg_count": int(cnt or 0),
                    "last_message": (last_msg or "").strip(),
                    "created_at": t.created_at,
                    "updated_at": t.updated_at,
                }
            )
        return ws_msg_rows, sessions

    async def get_overview_dashboard(self, *, days: int = 30) -> dict[str, Any]:
        """Build unified channel KPIs, daily/account charts, awaiting queue, and takeaways."""
        from datetime import time

        clean_days = normalize_days(days)
        now = datetime.now(UTC)
        today = now.date()
        first_day = today - timedelta(days=clean_days - 1)
        start = datetime.combine(first_day, time.min, tzinfo=UTC)
        prev_start = start - timedelta(days=clean_days)

        accounts = list(await self._accounts.list(limit=100))
        window_rows = await self._messages.list_window_rows(prev_start)
        non_comment_rows = await self._messages.list_recent_non_comment_rows()
        directory_rows = await self._contacts.list_directory_with_counts(limit=500)
        recent_rows = await self._messages.list_recent_global(limit=12)
        new_cur = await self._contacts.count_created_between(start, now + timedelta(seconds=1))
        new_prev = await self._contacts.count_created_between(prev_start, start)
        dm_cur = await self._autorules.count_logs_by_status_between(
            start, now + timedelta(seconds=1)
        )
        dm_prev = await self._autorules.count_logs_by_status_between(prev_start, start)
        pending_count = await self._pending.count_pending()
        ws_msg_rows, ws_sessions = await self._load_website_overview_data(prev_start)

        return assemble_overview_payload(
            days=clean_days,
            accounts=accounts,
            window_rows=window_rows,
            non_comment_rows=non_comment_rows,
            directory_rows=directory_rows,
            recent_rows=recent_rows,
            new_contacts_cur=new_cur,
            new_contacts_prev=new_prev,
            dm_cur=dm_cur,
            dm_prev=dm_prev,
            pending_approvals_count=pending_count,
            website_message_rows=ws_msg_rows,
            website_sessions=ws_sessions,
        )

    async def _refresh_if_stale(self, account: ChannelAccount, graph_version: str) -> None:
        """Refresh Meta token inspection metadata if unchecked or older than 12 hours."""
        if self._inspector is None or not account.is_active or account.platform in (
            "telegram",
            "email",
            "google_chat",
        ):
            return
        token, _ = self._decrypt_token_safe(account)
        if not token:
            return
        checked_at = account.token_checked_at
        if checked_at is not None:
            aware = (
                checked_at.replace(tzinfo=UTC)
                if checked_at.tzinfo is None
                else checked_at.astimezone(UTC)
            )
            if aware > datetime.now(UTC) - _STALE_TOKEN_AGE:
                return
        await self._inspector.refresh_meta_token(account, token, graph_version)

    async def verify_account_connection(self, account_id: int) -> TokenVerifyResult:
        """Live-verify an account token & ID against Meta Graph or Telegram Bot API."""
        account = await self.get_account(account_id)
        if self._inspector is None:
            raise ChannelDeliveryError("Verification client is unavailable.")
        cfg = await self._configs.get_singleton()
        token, decrypt_err = self._decrypt_token_safe(account)
        if decrypt_err:
            account.token_is_valid = False
            account.token_error = decrypt_err
            account.token_checked_at = utc_now()
            await self._uow.commit()
            return TokenVerifyResult(level="error", message=decrypt_err)

        result = await self._inspector.verify_connection(account, token, cfg.graph_api_version)
        await self._uow.commit()
        return result

    async def update_account(
        self,
        account_id: int,
        *,
        name: str | None = None,
        external_account_id: str | None = None,
        access_token: str | None = None,
        verify_token: str | None = None,
        webhook_secret: str | None = None,
        is_active: bool | None = None,
        ai_auto_reply: bool | None = None,
        ai_require_approval: bool | None = None,
    ) -> ChannelAccount:
        """Update channel credentials or settings while preserving blank secrets."""
        account = await self.get_account(account_id)
        if name is not None and name.strip():
            account.name = name.strip()
        if external_account_id is not None and external_account_id.strip():
            account.external_account_id = external_account_id.strip()
        if access_token is not None and access_token.strip():
            account.access_token_encrypted = self._cipher.encrypt(access_token.strip())
            account.token_is_valid = None
            account.token_checked_at = None
            account.token_error = ""
        if verify_token is not None:
            account.verify_token = verify_token.strip()
        if webhook_secret is not None and webhook_secret.strip():
            account.webhook_secret_encrypted = self._cipher.encrypt(webhook_secret.strip())
        if is_active is not None:
            account.is_active = is_active
        if ai_auto_reply is not None:
            account.ai_auto_reply = ai_auto_reply
        if ai_require_approval is not None:
            account.ai_require_approval = ai_require_approval
        await self._uow.commit()
        return account

    async def update_ai_settings(
        self,
        account_id: int,
        *,
        ai_auto_reply: bool,
        ai_require_approval: bool,
    ) -> ChannelAccount:
        """Toggle AI auto-reply & human approval switches for an account."""
        account = await self.get_account(account_id)
        account.ai_auto_reply = ai_auto_reply
        account.ai_require_approval = ai_require_approval
        await self._uow.commit()
        return account

    async def delete_or_deactivate_account(
        self, account_id: int, *, force: bool = False
    ) -> str:
        """Deactivate an active account with history unless forced/already paused."""
        account = await self.get_account(account_id)
        if not force and account.is_active:
            stats = await self._accounts.get_summary_counts(account_id)
            if stats["total_messages"] > 0 or stats["total_contacts"] > 0:
                account.is_active = False
                await self._uow.commit()
                return "deactivated"
        await self._accounts.delete(account)
        await self._uow.commit()
        return "deleted"

    async def upsert_autorule(
        self,
        *,
        account_id: int,
        media_id: str,
        reply_text: str,
        keywords: list[str] | str = "",
        public_reply: str = "",
        is_active: bool = True,
        name: str = "",
    ) -> AutoReplyRule:
        """Create or update an account default or per-post Instagram Auto-DM rule."""
        account = await self.get_account(account_id)
        clean_media = media_id.strip()
        parsed_kw = _parse_keywords(keywords)
        existing = await self._autorules.get_for_account_media(account_id, clean_media)
        if existing is not None:
            existing.reply_text = reply_text.strip()
            existing.keywords_json = parsed_kw
            existing.public_reply = public_reply.strip()[:300]
            existing.is_active = is_active
            if name.strip():
                existing.name = name.strip()
            await self._uow.commit()
            return existing

        rule = AutoReplyRule(
            account_id=account.id,
            name=name.strip() or (f"Post {clean_media}" if clean_media else "Default Auto-DM"),
            media_id=clean_media,
            keywords_json=parsed_kw,
            reply_text=reply_text.strip(),
            public_reply=public_reply.strip()[:300],
            is_active=is_active,
        )
        await self._autorules.add(rule)
        await self._uow.commit()
        return rule

    async def remove_autorule(self, account_id: int, media_id: str) -> bool:
        """Delete a post-specific Auto-DM rule so it falls back to the default rule."""
        await self.get_account(account_id)
        rule = await self._autorules.get_for_account_media(account_id, media_id.strip())
        if rule is None:
            return False
        await self._autorules.delete(rule)
        await self._uow.commit()
        return True

    async def get_account_detail(
        self,
        account_id: int,
        *,
        after: str = "",
        before: str = "",
        media_limit: int = 9,
    ) -> dict[str, Any]:
        """Assemble statistics, contacts, messages, token state, and Instagram media/rules."""
        account = await self.get_account(account_id)
        cfg = await self._configs.get_singleton()
        await self._refresh_if_stale(account, cfg.graph_api_version)

        stats = await self._accounts.get_summary_counts(account_id)
        contacts = await self._contacts.list_for_account_with_counts(account_id, limit=25)
        messages = await self._messages.list_recent_for_account(account_id, limit=25)
        clean_limit = media_limit if media_limit in (6, 9, 12, 24) else 9

        detail: dict[str, Any] = {
            "account": account,
            "global_config": cfg,
            "stats": stats,
            "contacts": [{"contact": c, "msg_count": cnt} for c, cnt in contacts],
            "messages": [{"message": m, "contact": c} for m, c in messages],
            "profile": None,
            "profile_error": "",
            "media": [],
            "next_cursor": "",
            "prev_cursor": "",
            "media_limit": clean_limit,
            "media_error": "",
            "default_rule": None,
            "rules_by_media": {},
            "dm_sent_by_media": {},
            "autologs": [],
        }

        if account.platform == "instagram":
            rules = list(await self._autorules.list_for_account(account_id))
            rules_by_media = {r.media_id: r for r in rules}
            detail["rules_by_media"] = rules_by_media
            detail["default_rule"] = rules_by_media.get("")
            detail["dm_sent_by_media"] = await self._autorules.sent_counts_by_media(account_id)

            token, decrypt_err = self._decrypt_token_safe(account)
            profile: InstagramProfileData | None = None
            profile_err = decrypt_err
            media_page = InstagramMediaPage()
            media_err = decrypt_err

            if not decrypt_err and self._inspector is not None:
                profile, profile_err = await self._inspector.fetch_instagram_profile(
                    account, token, cfg.graph_api_version
                )
                media_page, media_err = await self._inspector.fetch_instagram_media(
                    account,
                    token,
                    cfg.graph_api_version,
                    after=after,
                    before=before,
                    limit=clean_limit,
                )

            permalinks = {item.id: item.permalink for item in media_page.items}
            raw_logs = await self._autorules.list_logs_for_account(account_id, limit=25)
            autologs = [
                {
                    "log": log,
                    "contact": contact,
                    "permalink": permalinks.get(log.media_id, ""),
                }
                for log, contact in raw_logs
            ]
            detail.update(
                {
                    "profile": profile,
                    "profile_error": profile_err,
                    "media": media_page.items,
                    "next_cursor": media_page.next_cursor,
                    "prev_cursor": media_page.prev_cursor,
                    "media_error": media_err,
                    "autologs": autologs,
                }
            )

        await self._uow.commit()
        return detail
