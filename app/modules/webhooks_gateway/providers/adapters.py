"""Pluggable WebhookProviderAdapter interface and Meta/Telegram adapters (OCP)."""

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from app.core.security import verify_hmac_sha256_signature


@dataclass(frozen=True, slots=True)
class NormalizedWebhookEvent:
    """Provider-agnostic internal event produced by any WebhookProviderAdapter."""

    provider: str
    event_kind: str  # channel.message | channel.comment | custom
    platform: str
    external_account_id: str
    external_user_id: str
    external_event_id: str
    text: str = ""
    sender_name: str = ""
    media_id: str = ""
    message_type: str = "text"
    raw_payload: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class WebhookProviderAdapter(Protocol):
    """Contract allowing any third-party API webhook to plug cleanly into webhooks_gateway."""

    provider_slug: str

    def verify_challenge(
        self, query_params: Mapping[str, str], expected_verify_token: str
    ) -> str | None: ...

    def verify_signature(
        self, headers: Mapping[str, str], raw_body: bytes, secret: str
    ) -> bool: ...

    def extract_idempotency_key(self, raw_body: bytes, payload: dict[str, Any]) -> str: ...
    def normalize(
        self, payload: dict[str, Any], *, account_ref: str = ""
    ) -> list[NormalizedWebhookEvent]: ...


_IG_ATTACHMENT_TYPES = {"image": "image", "video": "video", "audio": "audio", "file": "document"}
_WA_MEDIA_TYPES = ("image", "video", "audio", "document", "sticker")


def _whatsapp_content(msg: dict[str, Any]) -> tuple[str, str]:
    """(message_type, display text) for a WhatsApp Cloud API message, per Django's processor."""
    kind = str(msg.get("type") or ("text" if "text" in msg else "unknown"))
    if kind == "text":
        return "text", str(msg.get("text", {}).get("body", ""))
    if kind in _WA_MEDIA_TYPES:
        media = msg.get(kind, {})
        return kind, str(media.get("caption") or media.get("filename") or "")
    if kind == "location":
        loc = msg.get("location", {})
        return "location", str(loc.get("name") or loc.get("address") or "Location Shared")
    if kind == "reaction":
        return "reaction", str(msg.get("reaction", {}).get("emoji", ""))
    if kind == "interactive":
        inter = msg.get("interactive", {})
        title = inter.get("button_reply", {}).get("title") or inter.get("list_reply", {}).get(
            "title"
        )
        return "text", str(title or "Interactive Response")
    return "unknown", ""


class MetaWebhookAdapter:
    """Handles WhatsApp, Instagram, and Facebook Meta Graph webhooks."""

    provider_slug = "meta"

    def verify_challenge(
        self, query_params: Mapping[str, str], expected_verify_token: str
    ) -> str | None:
        mode = query_params.get("hub.mode")
        token = query_params.get("hub.verify_token")
        challenge = query_params.get("hub.challenge")
        if (
            mode == "subscribe"
            and expected_verify_token
            and token
            and hmac.compare_digest(token.encode(), expected_verify_token.encode())
        ):
            return challenge or ""
        return None

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        sig = headers.get("x-hub-signature-256") or headers.get("X-Hub-Signature-256")
        if not secret:
            return True  # the gateway decides whether unsigned events are allowed (non-production)
        if sig is not None and not sig.isascii():
            return False
        return verify_hmac_sha256_signature(
            raw_body=raw_body, secret=secret, header_signature=sig, prefix="sha256="
        )

    def extract_idempotency_key(self, raw_body: bytes, payload: dict[str, Any]) -> str:
        entries = payload.get("entry", [])
        if entries:
            return f"meta:{entries[0].get('id', '')}:{hashlib.sha256(raw_body).hexdigest()[:24]}"
        return f"meta:{hashlib.sha256(raw_body).hexdigest()[:32]}"

    def normalize(
        self, payload: dict[str, Any], *, account_ref: str = ""
    ) -> list[NormalizedWebhookEvent]:
        events: list[NormalizedWebhookEvent] = []
        obj = str(payload.get("object", "")).lower()
        for entry in payload.get("entry", []):
            entry_id = str(entry.get("id", account_ref))
            # WhatsApp Cloud API messages
            for change in entry.get("changes", []):
                val = change.get("value", {})
                if change.get("field") == "messages":
                    phone_id = str(val.get("metadata", {}).get("phone_number_id", entry_id))
                    contacts = {
                        c.get("wa_id"): c.get("profile", {}).get("name", "")
                        for c in val.get("contacts", [])
                    }
                    for st in val.get("statuses", []):
                        events.append(
                            NormalizedWebhookEvent(
                                provider="meta",
                                event_kind="channel.status",
                                platform="whatsapp",
                                external_account_id=phone_id,
                                external_user_id=str(st.get("recipient_id", "")),
                                external_event_id=str(st.get("id", "")),
                                text=str(st.get("status", "")).lower(),
                                raw_payload=st,
                            )
                        )
                    for msg in val.get("messages", []):
                        sender = str(msg.get("from", ""))
                        msg_type, text_body = _whatsapp_content(msg)
                        events.append(
                            NormalizedWebhookEvent(
                                provider="meta",
                                event_kind="channel.message",
                                platform="whatsapp",
                                external_account_id=phone_id,
                                external_user_id=sender,
                                external_event_id=str(msg.get("id", "")),
                                text=text_body,
                                sender_name=str(contacts.get(sender, "")),
                                message_type=msg_type,
                                raw_payload=msg,
                            )
                        )
                elif change.get("field") == "comments":
                    from_obj = val.get("from", {})
                    if str(from_obj.get("id", "")) == entry_id:
                        continue  # our own comment / public reply: never auto-DM ourselves
                    events.append(
                        NormalizedWebhookEvent(
                            provider="meta",
                            event_kind="channel.comment",
                            platform="instagram",
                            external_account_id=entry_id,
                            external_user_id=str(from_obj.get("id", "")),
                            external_event_id=str(val.get("id", "")),
                            text=str(val.get("text", "")),
                            sender_name=str(from_obj.get("username", "")),
                            media_id=str(val.get("media", {}).get("id", "")),
                            message_type="comment",
                            raw_payload=val,
                        )
                    )
            # Instagram / Facebook Messenger messaging entries
            for messaging in entry.get("messaging", []):
                msg_obj = messaging.get("message")
                if not msg_obj or msg_obj.get("is_echo"):
                    continue
                platform = "instagram" if "instagram" in obj else "facebook"
                attachments = msg_obj.get("attachments") or []
                msg_type = (
                    _IG_ATTACHMENT_TYPES.get(str(attachments[0].get("type")), "unknown")
                    if attachments and not msg_obj.get("text")
                    else "text"
                )
                events.append(
                    NormalizedWebhookEvent(
                        provider="meta",
                        event_kind="channel.message",
                        platform=platform,
                        external_account_id=entry_id,
                        external_user_id=str(messaging.get("sender", {}).get("id", "")),
                        external_event_id=str(msg_obj.get("mid", "")),
                        text=str(msg_obj.get("text", "")),
                        message_type=msg_type,
                        raw_payload=messaging,
                    )
                )
        return events


class TelegramWebhookAdapter:
    """Handles Telegram Bot API webhook secret verification & Update parsing."""

    provider_slug = "telegram"

    def verify_challenge(
        self, query_params: Mapping[str, str], expected_verify_token: str
    ) -> str | None:
        return None

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        _ = raw_body
        if not secret:
            return False  # Telegram updates are only trusted with the per-bot secret token
        token = headers.get("x-telegram-bot-api-secret-token") or headers.get(
            "X-Telegram-Bot-Api-Secret-Token"
        )
        return bool(token and hmac.compare_digest(token.strip().encode(), secret.encode()))

    def extract_idempotency_key(self, raw_body: bytes, payload: dict[str, Any]) -> str:
        update_id = payload.get("update_id")
        return f"tg:{update_id}" if update_id is not None else hashlib.sha256(raw_body).hexdigest()

    def normalize(
        self, payload: dict[str, Any], *, account_ref: str = ""
    ) -> list[NormalizedWebhookEvent]:
        msg = payload.get("message")
        if not msg or (msg.get("chat") or {}).get("type", "private") != "private":
            return []  # group chats are ignored, like the Django provider
        sender = msg.get("from", {})
        chat_id = str(msg.get("chat", {}).get("id", sender.get("id", "")))
        sender_name = " ".join(
            p for p in [sender.get("first_name", ""), sender.get("last_name", "")] if p
        ).strip()
        return [
            NormalizedWebhookEvent(
                provider="telegram",
                event_kind="channel.message",
                platform="telegram",
                external_account_id=account_ref or "telegram_default",
                external_user_id=chat_id,
                # Telegram message ids are only unique per chat; the account keeps bots apart.
                external_event_id=f"tg_{account_ref}_{chat_id}_{msg.get('message_id', '')}",
                text=str(msg.get("text", "") or msg.get("caption", "")),
                message_type="text" if msg.get("text") else "unknown",
                sender_name=sender_name or str(sender.get("username", "")),
                raw_payload=msg,
            )
        ]


class _SharedSecretWebhookMixin:
    """Shared secret-header verification for custom JSON channel webhooks (Email / Google Meet)."""

    def verify_challenge(
        self, query_params: Mapping[str, str], expected_verify_token: str
    ) -> str | None:
        challenge = query_params.get("hub.challenge") or query_params.get("challenge")
        token = query_params.get("hub.verify_token") or query_params.get("verify_token")
        if (
            expected_verify_token
            and token
            and hmac.compare_digest(token.encode(), expected_verify_token.encode())
        ):
            return challenge or "ok"
        return None

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        _ = raw_body
        if not secret:
            return True
        token = (
            headers.get("x-webhook-secret")
            or headers.get("X-Webhook-Secret")
            or headers.get("authorization", "").removeprefix("Bearer ").strip()
        )
        return bool(token and hmac.compare_digest(token.encode(), secret.encode()))


class EmailWebhookAdapter(_SharedSecretWebhookMixin):
    """Handles inbound Email / Gmail bridge webhooks into the Email channel."""

    provider_slug = "email"

    def extract_idempotency_key(self, raw_body: bytes, payload: dict[str, Any]) -> str:
        msg_id = payload.get("message_id") or payload.get("id")
        if msg_id:
            return f"email:{msg_id}"
        return f"email:{hashlib.sha256(raw_body).hexdigest()[:32]}"

    def normalize(
        self, payload: dict[str, Any], *, account_ref: str = ""
    ) -> list[NormalizedWebhookEvent]:
        sender_email = str(
            payload.get("from_email")
            or payload.get("sender_email")
            or payload.get("from")
            or payload.get("email")
            or ""
        ).strip()
        if not sender_email:
            return []
        subject = str(payload.get("subject") or "").strip()
        body = str(
            payload.get("text") or payload.get("body") or payload.get("snippet") or ""
        ).strip()
        text = f"[{subject}] {body}".strip() if subject and body else (body or subject)
        receiver = str(
            payload.get("to") or payload.get("account_id") or account_ref or "default"
        ).strip()
        return [
            NormalizedWebhookEvent(
                provider="email",
                event_kind="channel.message",
                platform="email",
                external_account_id=receiver,
                external_user_id=sender_email.lower(),
                external_event_id=str(
                    payload.get("message_id")
                    or payload.get("id")
                    or hashlib.sha256(text.encode()).hexdigest()[:24]
                ),
                text=text,
                sender_name=str(payload.get("sender_name") or payload.get("name") or "").strip(),
                message_type="text",
                raw_payload=payload,
            )
        ]


class GoogleChatWebhookAdapter(_SharedSecretWebhookMixin):
    """Handles inbound Google Chat (chat.google.com) webhooks & Workspace events."""

    provider_slug = "google_chat"

    def extract_idempotency_key(self, raw_body: bytes, payload: dict[str, Any]) -> str:
        msg_obj = payload.get("message") or {}
        msg_id = msg_obj.get("name") or payload.get("message_id") or payload.get("id")
        if msg_id:
            return f"gchat:{msg_id}"
        return f"gchat:{hashlib.sha256(raw_body).hexdigest()[:32]}"

    def normalize(
        self, payload: dict[str, Any], *, account_ref: str = ""
    ) -> list[NormalizedWebhookEvent]:
        msg_obj = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        space_obj = payload.get("space") if isinstance(payload.get("space"), dict) else {}
        sender_obj = (
            msg_obj.get("sender")
            or payload.get("user")
            or (payload.get("sender") if isinstance(payload.get("sender"), dict) else {})
            or {}
        )
        space_id = str(
            space_obj.get("name")
            or payload.get("space_id")
            or payload.get("space_name")
            or account_ref
            or "default"
        ).strip()
        user_id = str(
            space_obj.get("name")
            or sender_obj.get("name")
            or sender_obj.get("email")
            or payload.get("sender_id")
            or payload.get("from")
            or ""
        ).strip()
        if not user_id:
            return []
        text = str(
            msg_obj.get("text") or payload.get("text") or payload.get("message") or ""
        ).strip()
        if not text:
            return []
        sender_name = str(
            space_obj.get("displayName")
            or sender_obj.get("displayName")
            or payload.get("sender_name")
            or payload.get("name")
            or ""
        ).strip()
        ext_acct = str(payload.get("account_id") or account_ref or "default").strip()
        ext_event = str(
            msg_obj.get("name")
            or payload.get("message_id")
            or payload.get("id")
            or hashlib.sha256(f"{space_id}:{user_id}:{text}".encode()).hexdigest()[:24]
        )
        return [
            NormalizedWebhookEvent(
                provider="google_chat",
                event_kind="channel.message",
                platform="google_chat",
                external_account_id=ext_acct,
                external_user_id=user_id,
                external_event_id=ext_event,
                text=text,
                sender_name=sender_name,
                message_type="text",
                raw_payload=payload,
            )
        ]


def default_webhook_adapters() -> dict[str, WebhookProviderAdapter]:
    """Instantiate built-in webhook vendor adapters."""
    adapters: tuple[WebhookProviderAdapter, ...] = (
        MetaWebhookAdapter(),
        TelegramWebhookAdapter(),
        EmailWebhookAdapter(),
        GoogleChatWebhookAdapter(),
    )
    return {a.provider_slug: a for a in adapters}
