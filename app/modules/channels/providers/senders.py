"""OCP ChannelSender strategy interface + WhatsApp, Instagram, Facebook & Telegram adapters."""

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import structlog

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


def build_channel_senders(http: ExternalHttpClient) -> dict[str, ChannelSender]:
    """Assemble default sender registry for all built-in platforms."""
    senders: tuple[ChannelSender, ...] = (
        MetaGraphSender(platform="whatsapp", http=http),
        MetaGraphSender(platform="instagram", http=http),
        MetaGraphSender(platform="facebook", http=http),
        MetaGraphSender(platform="messenger", http=http),
        TelegramSender(http=http),
    )
    return {s.platform: s for s in senders}
