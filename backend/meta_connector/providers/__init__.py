"""Channels: every chat platform the inbox talks to, in one registry.

WhatsApp, Instagram and Messenger come in through Meta's own webhook (/api/meta/webhook/) and are handled by
services/webhook_processor.py. Every other platform is a *provider*: a small module in this package that moves
messages in and out. Everything after "a message arrived" is shared: AI auto-reply, the approval queue, team
hand-off, the Inbox, contacts, CRM customer links, message and webhook logs.

Adding a channel (e.g. LinkedIn) is three steps; providers/README.md walks through them:
1. write providers/<name>.py implementing ChannelProvider (5 functions),
2. add a Channel(...) line to CHANNELS below,
3. add the platform to PlatformAccount.PLATFORM_CHOICES (one migration).
Webhooks then arrive at /api/meta/hooks/<name>/<account id>/ and the Channels pages show it everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Any, Protocol, runtime_checkable

from . import telegram


@runtime_checkable
class ChannelProvider(Protocol):
    """What a provider module must define (plain module-level functions)."""

    def authentic(self, account, request) -> bool:
        """Is this webhook call really from the provider (shared secret, signature)?"""

    def handle_update(self, account, payload: dict) -> Any:
        """Save the Contact + incoming Message and send message_received; return the Message or None (ignored update)."""

    def send_text(self, account, to: str, text: str) -> tuple[bool, dict, str, str | None]:
        """Send a reply: (ok, raw response, error message, the provider's message id)."""

    def verify(self, account) -> tuple[str, str]:
        """The "Verify connection" button: ("ok" | "warn" | "error", message for people)."""

    def setup(self, account, webhook_url: str) -> tuple[bool, str]:
        """Register our webhook URL with the provider when the account is saved: (ok, message)."""

    # Optional: describe(payload) -> str, one readable line for the webhook log ("Riya: price please?").


@dataclass(frozen=True)
class Channel:
    key: str  # PlatformAccount.platform
    label: str
    icon: str  # Font Awesome classes
    color: str  # text colour class for the icon
    max_text: int  # longest text message the platform accepts
    reply_window_hours: int | None = None  # free-form replies only this long after the contact's last message
    meta: bool = False  # comes in through Meta's webhook (Graph API tokens, Meta App settings)
    provider: ModuleType | None = None  # the provider module for everything that is not Meta

    @property
    def webhook_path(self) -> str:
        return "/api/meta/webhook/" if self.meta else f"/api/meta/hooks/{self.key}/<account id>/"


CHANNELS: dict[str, Channel] = {c.key: c for c in (
    Channel("whatsapp", "WhatsApp", "fa-brands fa-whatsapp", "text-wa", 4096, reply_window_hours=24, meta=True),
    Channel("instagram", "Instagram", "fa-brands fa-instagram", "text-ig", 1000, reply_window_hours=24, meta=True),
    Channel("facebook", "Messenger", "fa-brands fa-facebook-messenger", "text-[#0084FF]", 2000, reply_window_hours=24, meta=True),
    Channel("telegram", "Telegram", "fa-brands fa-telegram", "text-[#229ED9]", telegram.MAX_TEXT, provider=telegram),
)}
PROVIDERS: dict[str, ModuleType] = {key: c.provider for key, c in CHANNELS.items() if c.provider}


def channel(platform: str) -> Channel:
    """The channel for a platform key; an unknown key (old data) still gets a usable fallback."""
    return CHANNELS.get(platform) or Channel(platform or "unknown", (platform or "unknown").title(), "fa-solid fa-comments",
                                             "text-accent", 1000)


def get_provider(platform: str) -> ModuleType | None:
    return PROVIDERS.get(platform)


def describe_event(platform: str, payload: dict) -> str:
    """One readable line for a raw webhook (who said what, a delivery status, a comment), for the webhook log.
    A provider describes its own events with an optional describe(payload); Meta's shape is read here."""
    try:
        provider = get_provider(platform)
        if provider is not None:
            return provider.describe(payload) if hasattr(provider, "describe") else ""
        return _describe_meta(payload)
    except (AttributeError, IndexError, KeyError, TypeError):  # a payload shape we do not know: the raw JSON is still there
        return ""


def _describe_meta(payload: dict) -> str:
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if value.get("messages"):
                msg = value["messages"][0]
                name = ((value.get("contacts") or [{}])[0].get("profile") or {}).get("name") or msg.get("from", "")
                return f"{name}: {(msg.get('text') or {}).get('body') or '[' + msg.get('type', 'message') + ']'}"
            if value.get("statuses"):
                status = value["statuses"][0]
                return f"Delivery: {status.get('status', '?')} to {status.get('recipient_id', '?')}"
            if change.get("field") == "comments":
                return f"Comment by @{(value.get('from') or {}).get('username', '?')}: {value.get('text', '')}"
            if change.get("field"):
                return change["field"].replace("_", " ").capitalize()
        for event in entry.get("messaging") or []:
            if "message" in event:
                return f"DM: {event['message'].get('text') or '[attachment]'}"
            for kind in ("read", "reaction", "postback", "delivery"):
                if kind in event:
                    return kind.capitalize()
    return ""
