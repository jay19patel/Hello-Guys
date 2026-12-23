"""Gmail v1: read recent mail for the Google page and send mail for the whole app."""

import asyncio
import base64
import contextlib
import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from app.core.email import OutgoingEmail
from app.core.exceptions import ValidationError
from app.core.http_client import ExternalHttpClient
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService

GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


@dataclass(frozen=True, slots=True)
class GmailSummary:
    id: str
    thread_id: str
    sender: str
    subject: str
    snippet: str
    received_at: datetime | None
    unread: bool

    @property
    def url(self) -> str:
        return f"https://mail.google.com/mail/u/0/#all/{self.thread_id}"


def _clean_recipients(addresses: list[str]) -> list[str]:
    out = []
    for raw in addresses:
        addr = parseaddr(raw.strip())[1]
        if not _EMAIL_RE.match(addr):
            raise ValidationError(f"Invalid email address: {raw!r}", code="email.invalid_address")
        out.append(addr)
    return out


def build_mime(message: OutgoingEmail, *, sender: str = "") -> bytes:
    """RFC 5322 bytes with text + optional HTML alternative and attachments."""
    to = _clean_recipients(message.to)
    if not to:
        raise ValidationError("At least one recipient is required.", code="email.no_recipient")
    # Header values must be single-line, or a crafted subject could inject extra headers.
    subject = " ".join(message.subject.splitlines()).strip()
    mime = EmailMessage()
    mime["To"] = ", ".join(to)
    if message.cc:
        mime["Cc"] = ", ".join(_clean_recipients(message.cc))
    if sender:
        mime["From"] = sender
    if message.reply_to:
        mime["Reply-To"] = _clean_recipients([message.reply_to])[0]
    mime["Subject"] = subject
    mime.set_content(message.text or " ")
    if message.html:
        mime.add_alternative(message.html, subtype="html")
    for att in message.attachments:
        maintype, _, subtype = att.mime_type.partition("/")
        mime.add_attachment(
            att.content,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=att.filename.replace("/", "_").replace("\\", "_"),
        )
    return mime.as_bytes()


# Invisible padding that newsletters put in their preview text.
_INVISIBLE_RE = re.compile(r"[\u00ad\u034f\u061c\u200b-\u200f\u2060\ufeff]")


def _summary(data: dict[str, Any]) -> GmailSummary:
    headers = {
        h.get("name", "").lower(): h.get("value", "")
        for h in data.get("payload", {}).get("headers", [])
    }
    received: datetime | None = None
    if data.get("internalDate"):  # what Gmail itself sorts by; the Date header can lie
        received = datetime.fromtimestamp(int(data["internalDate"]) / 1000, UTC)
    elif headers.get("date"):
        with contextlib.suppress(TypeError, ValueError):
            received = parsedate_to_datetime(headers["date"])
    name, addr = parseaddr(headers.get("from", ""))
    snippet = _INVISIBLE_RE.sub("", html.unescape(str(data.get("snippet", ""))))
    return GmailSummary(
        id=str(data.get("id", "")),
        thread_id=str(data.get("threadId", "")),
        sender=name or addr,
        subject=headers.get("subject", "") or "(no subject)",
        snippet=" ".join(snippet.split()),
        received_at=received,
        unread="UNREAD" in data.get("labelIds", []),
    )


class GmailService:
    """Implements EmailSenderPort over the connected Google account."""

    _BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

    def __init__(self, *, oauth: GoogleOAuthService, http: ExternalHttpClient) -> None:
        self._oauth = oauth
        self._http = http

    async def has_scope(self, scope: str) -> bool:
        acct = await self._oauth.get_status()
        return bool(acct.refresh_token_encrypted) and scope in (acct.scopes_json or [])

    async def send_email(self, message: OutgoingEmail) -> str:
        token, acct = await self._oauth.get_access_token()
        raw = base64.urlsafe_b64encode(build_mime(message, sender=acct.email)).decode("ascii")
        resp = await self._http.request(
            "POST",
            f"{self._BASE}/messages/send",
            headers={"Authorization": f"Bearer {token}"},
            json={"raw": raw},
        )
        return str(resp.json().get("id", ""))

    async def list_recent(self, *, query: str = "", limit: int = 15) -> list[GmailSummary]:
        """Newest inbox messages (metadata only: sender, subject, snippet)."""
        token, _ = await self._oauth.get_access_token()
        auth = {"Authorization": f"Bearer {token}"}
        params: dict[str, Any] = {"maxResults": max(1, min(limit, 50))}
        params["q"] = query.strip()[:200] if query.strip() else "in:inbox"
        listing = await self._http.request(
            "GET", f"{self._BASE}/messages", headers=auth, params=params
        )
        # shortcut: one metadata call per message (max 50); switch to batch API if pages feel slow.
        messages = await asyncio.gather(
            *(
                self._http.request(
                    "GET",
                    f"{self._BASE}/messages/{ref['id']}",
                    headers=auth,
                    params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
                )
                for ref in listing.json().get("messages", [])
            )
        )
        out = [_summary(resp.json()) for resp in messages]
        return out
