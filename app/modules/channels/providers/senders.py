"""OCP ChannelSender strategy interface + WhatsApp, Instagram, Facebook & Telegram adapters."""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

import structlog

from app.core.email import EmailSenderPort, OutgoingEmail
from app.core.http_client import ExternalHttpClient
from app.modules.channels.exceptions import ChannelDeliveryError
from app.modules.channels.models.channel_models import ChannelAccount, ChannelContact


@dataclass(frozen=True, slots=True)
class OutboundSendResult:
    external_message_id: str


@runtime_checkable
class ChannelSender(Protocol):
    """Outbound delivery contract implemented per messaging platform (OCP/LSP)."""

    platform: str

    async def send_text(
        self,
        *,
        account: ChannelAccount,
        access_token: str,
        contact: ChannelContact,
        text: str,
        comment_id: str = "",
    ) -> OutboundSendResult: ...


_log = structlog.get_logger(__name__)


async def _post(http: ExternalHttpClient, url: str, **kwargs: Any) -> dict[str, Any]:
    """POST and return the JSON body; any failure becomes a ChannelDeliveryError (HTTP 502).

    The error never carries the URL or upstream text: Telegram URLs contain the bot token.
    """
    try:
        resp = await http.request("POST", url, **kwargs)
        data = resp.json()
    except Exception as exc:  # httpx, retry exhaustion, ExternalServiceError, bad JSON
        details = getattr(exc, "details", None)
        code = details.get("status_code") if isinstance(details, dict) else None
        _log.warning("channel_send_failed", error_type=type(exc).__name__, status_code=code)
        suffix = f" (HTTP {code})" if code else ""
        raise ChannelDeliveryError(f"The platform did not accept the message{suffix}.") from None
    return data if isinstance(data, dict) else {}


class MetaGraphSender:
    """Shared async Meta Graph sender for WhatsApp, Instagram, and Facebook Messenger."""

    def __init__(
        self, *, platform: str, http: ExternalHttpClient, graph_version: str = "v21.0"
    ) -> None:
        self.platform = platform
        self._http = http
        self._version = graph_version

    async def send_text(
        self,
        *,
        account: ChannelAccount,
        access_token: str,
        contact: ChannelContact,
        text: str,
        comment_id: str = "",
    ) -> OutboundSendResult:
        headers = {"Authorization": f"Bearer {access_token}"}
        if self.platform == "whatsapp":
            url = (
                f"https://graph.facebook.com/{self._version}/{account.external_account_id}/messages"
            )
            payload = {
                "messaging_product": "whatsapp",
                "to": contact.external_user_id,
                "type": "text",
                "text": {"body": text},
            }
            data = await _post(self._http, url, headers=headers, json=payload)
            msg_id = str((data.get("messages") or [{}])[0].get("id", ""))
            return OutboundSendResult(external_message_id=msg_id)

        url = f"https://graph.facebook.com/{self._version}/me/messages"
        # Private Reply to a comment: the commenter has not DMed us, so address the comment.
        recipient = {"comment_id": comment_id} if comment_id else {"id": contact.external_user_id}
        payload = {"recipient": recipient, "message": {"text": text}}
        data = await _post(self._http, url, headers=headers, json=payload)
        return OutboundSendResult(external_message_id=str(data.get("message_id", "")))


class TelegramSender:
    """Async Telegram Bot API text sender."""

    platform = "telegram"

    def __init__(self, *, http: ExternalHttpClient) -> None:
        self._http = http

    async def send_text(
        self,
        *,
        account: ChannelAccount,
        access_token: str,
        contact: ChannelContact,
        text: str,
        comment_id: str = "",
    ) -> OutboundSendResult:
        _ = comment_id
        if not access_token:
            raise ChannelDeliveryError("No bot token saved for this Telegram account.")
        url = f"https://api.telegram.org/bot{access_token}/sendMessage"
        chat = contact.external_user_id
        data = await _post(self._http, url, json={"chat_id": chat, "text": text})
        msg_id = str((data.get("result") or {}).get("message_id", ""))
        # Same id shape as inbound Telegram messages (unique per account + chat).
        ext_id = f"tg_{account.external_account_id}_{chat}_{msg_id}"
        return OutboundSendResult(external_message_id=ext_id)


class EmailChannelSender:
    """Outbound email channel sender backed by EmailSenderPort (Gmail)."""

    platform = "email"

    def __init__(self, *, email_sender: EmailSenderPort | None = None) -> None:
        self._email_sender = email_sender

    async def send_text(
        self,
        *,
        account: ChannelAccount,
        access_token: str,
        contact: ChannelContact,
        text: str,
        comment_id: str = "",
    ) -> OutboundSendResult:
        _ = access_token, comment_id
        recipient = (contact.email or contact.external_user_id or "").strip()
        if "@" not in recipient:
            raise ChannelDeliveryError("Contact does not have a valid email address.")
        if self._email_sender is None:
            raise ChannelDeliveryError(
                "Email delivery is not configured. Connect Google (with Gmail) on the Google page."
            )
        try:
            msg_id = await self._email_sender.send_email(
                OutgoingEmail(
                    to=[recipient],
                    subject=f"Message from {account.name}",
                    text=text,
                )
            )
        except Exception as exc:
            _log.warning("email_channel_send_failed", error_type=type(exc).__name__)
            raise ChannelDeliveryError(
                "Could not send email. "
                "Connect Google (with Gmail send permission) on the Google page."
            ) from exc
        return OutboundSendResult(external_message_id=msg_id or f"email_{uuid4().hex}")


class GoogleChatChannelSender:
    """Outbound Google Chat sender (Google Chat API via OAuth or Space Webhook URL)."""

    platform = "google_chat"

    def __init__(self, *, http: ExternalHttpClient, chat_service: Any = None) -> None:
        self._http = http
        self._chat = chat_service

    async def send_text(
        self,
        *,
        account: ChannelAccount,
        access_token: str,
        contact: ChannelContact,
        text: str,
        comment_id: str = "",
    ) -> OutboundSendResult:
        _ = comment_id
        token = access_token.strip()
        if token.startswith(("http://", "https://")):
            data = await _post(self._http, token, json={"text": text})
            msg_id = str(data.get("name") or data.get("id") or f"gchat_{uuid4().hex}")
            return OutboundSendResult(external_message_id=msg_id)
        if self._chat is not None:
            try:
                msg_name = await self._chat.send_message(
                    space_name=contact.external_user_id, text=text
                )
                return OutboundSendResult(
                    external_message_id=msg_name or f"gchat_{uuid4().hex}"
                )
            except Exception as exc:
                _log.warning("google_chat_send_failed", error_type=type(exc).__name__)
                raise ChannelDeliveryError(
                    "Could not send Google Chat message. Reconnect Google with Chat permission."
                ) from exc
        return OutboundSendResult(external_message_id=f"gchat_{uuid4().hex}")


def build_channel_senders(
    http: ExternalHttpClient,
    *,
    email_sender: EmailSenderPort | None = None,
    google_chat_sender: Any = None,
) -> dict[str, ChannelSender]:
    """Assemble default sender registry for all built-in platforms."""
    senders: tuple[ChannelSender, ...] = (
        MetaGraphSender(platform="whatsapp", http=http),
        MetaGraphSender(platform="instagram", http=http),
        MetaGraphSender(platform="facebook", http=http),
        MetaGraphSender(platform="messenger", http=http),
        TelegramSender(http=http),
        EmailChannelSender(email_sender=email_sender),
        GoogleChatChannelSender(http=http, chat_service=google_chat_sender),
    )
    return {s.platform: s for s in senders}
