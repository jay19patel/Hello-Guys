"""Provider-neutral outgoing email port.

Modules that need to send mail (invoices, proposals, documents) depend on EmailSenderPort
only, so the provider (Gmail today, SMTP or another API later) can change without touching them.
"""

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class EmailAttachment:
    filename: str
    content: bytes
    mime_type: str = "application/octet-stream"


@dataclass(frozen=True, slots=True)
class OutgoingEmail:
    to: list[str]
    subject: str
    text: str
    html: str = ""
    cc: list[str] = field(default_factory=list)
    reply_to: str = ""
    attachments: list[EmailAttachment] = field(default_factory=list)


@runtime_checkable
class EmailSenderPort(Protocol):
    async def send_email(self, message: OutgoingEmail) -> str:
        """Send the message and return the provider's message id."""
        ...
