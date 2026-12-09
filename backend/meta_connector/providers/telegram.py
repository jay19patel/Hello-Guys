"""Telegram bot channel.

The account's access token is the bot token from @BotFather (stored encrypted). Its verify_token is the secret
Telegram sends back in the X-Telegram-Bot-Api-Secret-Token header with every update, so forged calls are refused.
Only private chats are handled; group messages are ignored.
"""

import hmac
import logging

import requests

from meta_connector.models import Contact, Message, PlatformAccount
from meta_connector.signals import message_received

logger = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"
MAX_TEXT = 4096


def _call(account: PlatformAccount, method: str, **payload) -> tuple[bool, dict, str]:
    token = account.get_access_token()
    if not token:
        return False, {}, "No bot token saved."
    try:
        data = requests.post(API.format(token=token, method=method), json=payload, timeout=10).json()
    except (requests.RequestException, ValueError) as exc:
        # The URL holds the bot token, so never put the exception text (which includes it) in logs or messages.
        logger.warning("Telegram %s failed for account %s: %s", method, account.pk, type(exc).__name__)
        return False, {}, f"Could not reach Telegram ({type(exc).__name__})."
    if not data.get("ok"):
        return False, data, data.get("description", "Telegram error")
    return True, data.get("result") or {}, ""


def authentic(account: PlatformAccount, request) -> bool:
    sent = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    return bool(account.verify_token) and hmac.compare_digest(sent, account.verify_token)


def _external_id(account: PlatformAccount, chat_id, message_id) -> str:
    return f"tg_{account.pk}_{chat_id}_{message_id}"  # Telegram message ids are only unique inside one chat


def handle_update(account: PlatformAccount, payload: dict) -> Message | None:
    msg = payload.get("message")
    if not msg or (msg.get("chat") or {}).get("type") != "private":
        return None
    chat, sender = msg["chat"], msg.get("from") or {}
    name = " ".join(p for p in (sender.get("first_name"), sender.get("last_name")) if p)
    contact, _ = Contact.objects.get_or_create(
        platform_account=account, platform_user_id=str(chat["id"]),
        defaults={"name": name, "username": sender.get("username", ""), "raw_profile_data": sender},
    )
    if msg.get("text"):
        kind = Message.TYPE_TEXT
    elif msg.get("photo"):
        kind = Message.TYPE_IMAGE
    elif msg.get("voice") or msg.get("audio"):
        kind = Message.TYPE_AUDIO
    elif msg.get("video"):
        kind = Message.TYPE_VIDEO
    elif msg.get("document"):
        kind = Message.TYPE_DOCUMENT
    elif msg.get("sticker"):
        kind = Message.TYPE_STICKER
    elif msg.get("location"):
        kind = Message.TYPE_LOCATION
    else:
        kind = Message.TYPE_UNKNOWN
    message, created = Message.objects.get_or_create(
        message_id=_external_id(account, chat["id"], msg["message_id"]),
        defaults={
            "platform_account": account, "contact": contact, "direction": Message.DIRECTION_INCOMING,
            "message_type": kind, "message_text": msg.get("text", ""), "caption": msg.get("caption", ""),
            "raw_payload": payload,
        },
    )
    if not created:
        return None  # Telegram re-delivered an update we already have
    contact.update_last_message_time()
    message_received.send(sender=Message, message=message)
    return message


def describe(payload: dict) -> str:
    """One readable line for the webhook log: "Riya: price please?" or the kind of update."""
    msg = payload.get("message") or payload.get("edited_message") or {}
    if not msg:
        return next((k.replace("_", " ").capitalize() for k in payload if k != "update_id"), "Update")
    who = (msg.get("from") or {}).get("first_name") or (msg.get("chat") or {}).get("title") or "?"
    kind = next((k for k in ("photo", "voice", "video", "document", "sticker", "location", "contact") if k in msg), "message")
    return f"{who}: {msg.get('text') or msg.get('caption') or f'[{kind}]'}"


def send_text(account: PlatformAccount, to: str, text: str) -> tuple[bool, dict, str, str | None]:
    ok, data, error = _call(account, "sendMessage", chat_id=to, text=text[:MAX_TEXT])
    return ok, data, error, _external_id(account, to, data["message_id"]) if ok else None


def verify(account: PlatformAccount) -> tuple[str, str]:
    ok, me, error = _call(account, "getMe")
    if not ok:
        if error.startswith("Could not reach"):
            return "error", error
        return "error", f"Telegram rejected the bot token: {error}. Copy it again from @BotFather."
    who = f"@{me.get('username', 'bot')}"
    ok, hook, error = _call(account, "getWebhookInfo")
    if not ok or not hook.get("url"):
        return "warn", f"Connected as {who}, but no webhook is set, so messages will not arrive. Save the account again."
    if hook.get("last_error_message"):
        return "warn", f"Connected as {who}. Telegram's last delivery error: {hook['last_error_message']}."
    return "ok", f"Connected as {who}. Messages are arriving at this server."


def setup(account: PlatformAccount, webhook_url: str) -> tuple[bool, str]:
    ok, _, error = _call(account, "setWebhook", url=webhook_url, secret_token=account.verify_token,
                         allowed_updates=["message"], drop_pending_updates=False)
    return ok, "" if ok else f"Telegram did not accept the webhook: {error}"
