"""Customer 360 and Deal 360 pages: everything linked to a customer shows in one place."""

import httpx
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.helpers import web_login


async def _login(client: httpx.AsyncClient) -> None:
    await web_login(client, "founder")


async def _seed_whatsapp_chat(engine: AsyncEngine, wa_id: str) -> int:
    async with AsyncSession(engine, expire_on_commit=False) as s:
        acct = ChannelAccount(platform="whatsapp", name="Studio WA", external_account_id="pn1")
        s.add(acct)
        await s.flush()
        contact = ChannelContact(account_id=acct.id, external_user_id=wa_id, name="Priya")
        s.add(contact)
        await s.flush()
        s.add(
            ChannelMessage(
                account_id=acct.id,
                contact_id=contact.id,
                external_message_id="wamid.1",
                direction="incoming",
                text="Hi, need a WhatsApp bot for my clinic",
            )
        )
        await s.commit()
        return contact.id


async def test_customer_and_deal_pages_link_everything(
    client: httpx.AsyncClient, sqlite_engine: AsyncEngine
) -> None:
    await _login(client)
    # A WhatsApp chat from +91 98765 43210 arrives before the customer exists.
    contact_id = await _seed_whatsapp_chat(sqlite_engine, "919876543210")

    created = await client.post(
        "/web/crm/opportunities",
        data={
            "customer_name": "Priya Sharma",
            "title": "Clinic WhatsApp bot",
            "phone": "98765 43210",
            "estimated_value": "70000",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    deals = (await client.get("/api/v1/crm/opportunities")).json()
    items = deals["items"] if isinstance(deals, dict) else deals
    opp = next(o for o in items if o["title"] == "Clinic WhatsApp bot")
    cid, oid = opp["customer_id"], opp["id"]

    # Name only, no phone/email: must reuse Priya, not create a twin.
    again = await client.post(
        "/web/crm/opportunities",
        data={"customer_name": "priya sharma", "title": "Website refresh"},
        follow_redirects=False,
    )
    assert again.status_code == 303
    custs = (await client.get("/api/v1/crm/customers")).json()
    cust_items = custs["items"] if isinstance(custs, dict) else custs
    assert sum(1 for c in cust_items if c["name"].lower() == "priya sharma") == 1

    # Deal page actions return to the deal page.
    pay = await client.post(
        f"/web/crm/payments?next=/sales/deals/{oid}",
        data={"opportunity_id": str(oid), "amount": "35000", "due_date": "2026-12-01"},
        follow_redirects=False,
    )
    assert pay.headers["location"] == f"/sales/deals/{oid}"
    note = await client.post(
        f"/web/crm/customers/{cid}/note",
        data={"body": "Wants Hindi + English replies", "opportunity_id": str(oid)},
        follow_redirects=False,
    )
    assert note.headers["location"] == f"/sales/customers/{cid}"
    fu = await client.post(
        f"/web/crm/customers/{cid}/followup",
        data={"title": "Send demo video"},
        follow_redirects=False,
    )
    assert fu.status_code == 303
    proj = await client.post(
        "/web/pms/projects",
        data={"name": "Clinic bot build", "customer_id": str(cid), "opportunity_id": str(oid)},
        follow_redirects=False,
    )
    assert proj.status_code == 303

    page = await client.get(f"/sales/customers/{cid}")
    assert page.status_code == 200
    html = page.text
    for expected in (
        "Clinic WhatsApp bot",  # deal
        "Website refresh",  # second deal, same customer
        "need a WhatsApp bot for my clinic",  # chat matched by phone
        "matched by phone",
        "Wants Hindi + English replies",  # note
        "Send demo video",  # follow-up
        "Clinic bot build",  # project
        "₹35,000",  # payment
    ):
        assert expected in html, expected

    deal = await client.get(f"/sales/deals/{oid}")
    assert deal.status_code == 200
    assert "Clinic bot build" in deal.text and "₹35,000" in deal.text
    assert "Website refresh" not in deal.text  # other deal stays on the customer page only
    assert (await client.get("/sales/deals/99999")).status_code == 404

    # Inbox shows who the chat belongs to instead of "Create lead".
    inbox = await client.get(f"/chats/inbox?kind=contact&selected_id={contact_id}")
    assert f"/sales/customers/{cid}" in inbox.text

    edit = await client.post(
        f"/web/crm/customers/{cid}/edit",
        data={"name": " ", "lifecycle_stage": "customer"},
        follow_redirects=False,
    )
    assert edit.status_code in (400, 422)
