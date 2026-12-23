"""Founder workflows: payments + invoice, reminders, My Day nudges, inbox, lead dedupe."""

from datetime import date, timedelta

import httpx
from tests.helpers import web_login


async def _login_admin(client: httpx.AsyncClient) -> None:
    await web_login(client, "founder")


async def _create_deal(client: httpx.AsyncClient, **extra: object) -> dict[str, object]:
    payload = {"customer_name": "Priya Sharma", "title": "Clinic bot", "phone": "98765 43210"}
    payload.update(extra)  # type: ignore[arg-type]
    resp = await client.post("/api/v1/crm/opportunities", json=payload)
    assert resp.status_code == 201, resp.text
    data: dict[str, object] = resp.json()
    return data


async def test_payment_invoice_reminder_and_my_day(client: httpx.AsyncClient) -> None:
    await _login_admin(client)
    opp = await _create_deal(client)
    overdue = (date.today() - timedelta(days=3)).isoformat()

    created = await client.post(
        "/web/crm/payments",
        data={
            "opportunity_id": str(opp["id"]),
            "amount": "1,00,000",
            "due_date": overdue,
            "invoice_number": "NJ-001",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303

    bad = await client.post(
        "/web/crm/payments",
        data={"opportunity_id": str(opp["id"]), "amount": "abc"},
        follow_redirects=False,
    )
    assert bad.status_code == 422  # a clear validation error, not a 500

    page = await client.get("/sales/payments")
    assert page.status_code == 200
    assert "₹1,00,000" in page.text or "₹100,000" in page.text
    assert "overdue" in page.text
    assert "https://wa.me/919876543210?text=" in page.text  # 10-digit number gets +91

    # Invoice: the customer pays exactly the amount entered, no tax added.
    ms_id = page.text.split("/sales/invoices/")[1].split('"')[0]
    inv = await client.get(f"/sales/invoices/{ms_id}")
    assert inv.status_code == 200
    assert inv.text.count("₹100,000") == 2  # line item and total
    assert "GST" not in inv.text

    today_page = await client.get("/my-day/dash")
    assert "Priya Sharma</a> owes" in today_page.text

    hub = await client.get("/")
    assert "1 Overdue Payment" in hub.text
    assert "Set up your workspace" in hub.text

    remind = await client.post(f"/web/crm/payments/{ms_id}/remind", follow_redirects=False)
    assert remind.status_code == 303
    fups = await client.get("/my-day/follow-ups")
    assert "Collect ₹100,000 from Priya Sharma" in fups.text

    for _ in range(2):  # double-click safe
        paid = await client.post(f"/web/crm/payments/{ms_id}/paid", follow_redirects=False)
        assert paid.status_code == 303
    page = await client.get("/sales/payments")
    assert "paid" in page.text


async def test_deal_rules_and_public_lead_dedupe(client: httpx.AsyncClient) -> None:
    await _login_admin(client)
    opp = await _create_deal(client, email="priya@clinic.in")
    oid = opp["id"]

    lost = await client.patch(
        f"/api/v1/crm/opportunities/{oid}/status",
        json={"status": "lost", "lost_reason": "budget"},
    )
    assert lost.json()["status"] == "lost"
    reopened = await client.patch(f"/api/v1/crm/opportunities/{oid}/status", json={"status": "new"})
    assert reopened.json()["status"] == "new"
    same = await client.patch(f"/api/v1/crm/opportunities/{oid}/status", json={"status": "new"})
    assert same.status_code == 200  # same stage is a quiet no-op

    blank = await client.post(
        "/api/v1/crm/opportunities", json={"customer_name": "   ", "title": "x"}
    )
    assert blank.status_code == 422

    bad_currency = await client.post(
        "/api/v1/crm/opportunities",
        json={"customer_name": "A", "title": "x", "currency": "rupees"},
    )
    assert bad_currency.status_code == 422

    lead = {"customer_name": "Priya Sharma", "title": "Website help", "email": "priya@clinic.in"}
    first = await client.post("/api/v1/crm/public/leads", json=lead)
    second = await client.post("/api/v1/crm/public/leads", json=lead)
    assert first.status_code == second.status_code == 201
    assert first.json()["inquiry_id"] == second.json()["inquiry_id"]


async def test_inbox_page_filters_and_empty_state(client: httpx.AsyncClient) -> None:
    await _login_admin(client)
    page = await client.get("/chats/inbox")
    assert page.status_code == 200
    assert "No conversations yet." in page.text
    filtered = await client.get("/chats/inbox?source=whatsapp")
    assert filtered.status_code == 200
    too_many = await client.get("/api/v1/inbox?limit=100000")
    assert too_many.status_code == 422
