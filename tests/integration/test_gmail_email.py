"""Gmail inbox on /google and the app-wide email port (invoice by email)."""

import base64
import json

import httpx
import pytest
import respx
from app.core.email import EmailAttachment, OutgoingEmail
from app.core.exceptions import ValidationError
from app.modules.google_workspace.services.gmail_service import build_mime
from tests.helpers import connect_google, web_login

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


def test_build_mime_attachments_and_header_safety() -> None:
    raw = build_mime(
        OutgoingEmail(
            to=["Priya <priya@clinic.in>"],
            subject="Invoice\r\nBcc: attacker@evil.com",
            text="hi",
            html="<b>hi</b>",
            attachments=[EmailAttachment("../inv.pdf", b"%PDF", "application/pdf")],
        ),
        sender="founder@studio.in",
    ).decode()
    assert "To: priya@clinic.in" in raw
    assert "\nBcc:" not in raw  # newline in subject cannot add a header
    assert 'filename=".._inv.pdf"' in raw  # path separators stripped
    assert "text/html" in raw
    with pytest.raises(ValidationError):
        build_mime(OutgoingEmail(to=["not-an-email"], subject="x", text="y"))
    with pytest.raises(ValidationError):
        build_mime(OutgoingEmail(to=[], subject="x", text="y"))


@respx.mock
async def test_gmail_inbox_and_email_invoice(client: httpx.AsyncClient) -> None:
    await web_login(client, "founder")
    await connect_google(client, "founder", email="founder@studio.in")
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "ya29.x", "expires_in": 3600})
    )
    respx.get(f"{GMAIL}/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})
    )
    respx.get(f"{GMAIL}/messages/m1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "m1",
                "threadId": "t1",
                "snippet": "Can we move the demo?",
                "labelIds": ["INBOX", "UNREAD"],
                "payload": {
                    "headers": [
                        {"name": "From", "value": "Rohan <rohan@finedge.in>"},
                        {"name": "Subject", "value": "Demo timing"},
                        {"name": "Date", "value": "Thu, 17 Dec 2026 10:00:00 +0530"},
                    ]
                },
            },
        )
    )
    send = respx.post(f"{GMAIL}/messages/send").mock(
        return_value=httpx.Response(200, json={"id": "sent1"})
    )

    page = await client.get("/google/mail")
    assert "Demo timing" in page.text and "Rohan" in page.text

    opp = await client.post(
        "/api/v1/crm/opportunities",
        json={"customer_name": "Priya", "title": "Clinic bot", "email": "priya@clinic.in"},
    )
    created = await client.post(
        "/web/crm/payments",
        data={"opportunity_id": str(opp.json()["id"]), "amount": "10000", "invoice_number": "A1"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    payments = await client.get("/sales/payments")
    ms_id = payments.text.split("/sales/invoices/")[1].split('"')[0]

    sent = await client.post(f"/web/crm/payments/{ms_id}/email", follow_redirects=False)
    assert sent.status_code == 303
    assert send.called
    raw = base64.urlsafe_b64decode(json.loads(send.calls.last.request.content)["raw"]).decode()
    assert "To: priya@clinic.in" in raw
    assert "Subject: Invoice A1 from" in raw
    assert 'filename="A1.html"' in raw
    payments = await client.get("/sales/payments")
    assert "invoiced" in payments.text
