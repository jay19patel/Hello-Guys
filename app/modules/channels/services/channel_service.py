"""Omnichannel messaging, Auto-DM comment matching, and AI auto-reply approval service."""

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
from app.modules.hello_guy_ai.services.ai_mode import is_ai_enabled
from app.modules.webhooks_gateway.providers.adapters import NormalizedWebhookEvent
from app.shared.mixins import utc_now

_log = structlog.get_logger(__name__)
# Delivery receipts only move forward (Django _WA_STATUS_RANK).
_STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3, "failed": 3}
# Platform text limits: Instagram/Messenger 1000 chars, WhatsApp and Telegram 4096.
_MAX_TEXT = {"whatsapp": 4096, "telegram": 4096}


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
            platform=platform.lower().strip(),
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
            rule_id=rule.id, external_trigger_id=trigger_id, status="sent"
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
