"""Chats > Contacts: everyone who really reached out, and nobody who did not."""

from datetime import UTC, datetime, timedelta

import httpx
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.crm.models.crm_models import Customer, Opportunity
from app.modules.hello_guy_ai.models.ai_models import Thread
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.helpers import web_login


async def _seed(engine: AsyncEngine) -> None:
    now = datetime.now(UTC)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        wa = ChannelAccount(platform="whatsapp", name="Studio WA", external_account_id="pn1")
        ig = ChannelAccount(platform="instagram", name="Studio IG", external_account_id="ig1")
        s.add_all([wa, ig])
        await s.flush()
        priya = ChannelContact(account_id=wa.id, external_user_id="919876543210", name="Priya")
        rahul = ChannelContact(account_id=wa.id, external_user_id="919111111111", name="Rahul")
        fan = ChannelContact(account_id=ig.id, external_user_id="ig_fan", username="just_a_fan")
        spam = ChannelContact(
            account_id=wa.id, external_user_id="91000", name="Spam", is_blocked=True
        )
        s.add_all([priya, rahul, fan, spam])
        await s.flush()

        def msg(
            contact: ChannelContact, ext: str, direction: str, ago: int, kind: str = "text"
        ) -> ChannelMessage:
            return ChannelMessage(
                account_id=contact.account_id,
                contact_id=contact.id,
                external_message_id=ext,
                direction=direction,
                message_type=kind,
                text=f"{ext} text",
                created_at=now - timedelta(hours=ago),
            )

        s.add_all(
            [
                msg(priya, "p1", "incoming", 5),  # waiting for us
                msg(rahul, "r1", "incoming", 9),
                msg(rahul, "r2", "outgoing", 8),  # we replied
                msg(fan, "f1", "incoming", 3, kind="comment"),  # only commented
                msg(spam, "s1", "incoming", 1),
            ]
        )
        # Priya is already a CRM customer (matched by phone).
        priya_cust = Customer(
            name="Priya Sharma", phone="+919876543210", lifecycle_stage="customer"
        )
        # A real website visitor who left details, and a staff demo chat that must not show.
        meera = Customer(name="Meera Iyer", email="meera@example.com")
        demo = Customer(name="Demo Visitor", email="demo@example.com")
        s.add_all([priya_cust, meera, demo])
        real_chat = Thread(agent_id="website_assistant", title="Website", source="public_widget")
        demo_chat = Thread(
            agent_id="website_assistant", title="Demo · Sara", source="public_widget"
        )
        s.add_all([real_chat, demo_chat])
        await s.flush()
        s.add_all(
            [
                Opportunity(customer_id=meera.id, title="Clinic bot", thread_id=real_chat.id),
                Opportunity(customer_id=demo.id, title="Demo lead", thread_id=demo_chat.id),
            ]
        )
        await s.commit()


async def test_contacts_lists_only_people_who_really_reached_out(
    client: httpx.AsyncClient, sqlite_engine: AsyncEngine
) -> None:
    await web_login(client, "founder")
    await _seed(sqlite_engine)

    page = await client.get("/chats/contacts")
    assert page.status_code == 200
    html = page.text
    for shown in ("Priya", "Rahul", "Meera Iyer", "Clinic bot"):
        assert shown in html
    for hidden in ("just_a_fan", "Spam", "Demo Visitor", "Demo lead"):
        assert hidden not in html
    assert "3 contacts" in html
    assert 'href="/sales/customers/' in html and "Priya Sharma" in html  # linked to CRM
    assert "Add to CRM" in html  # Rahul is not in the CRM yet

    waiting = (await client.get("/chats/contacts?status=waiting&source=whatsapp")).text
    assert "Priya" in waiting and "Rahul" not in waiting and "1 contact<" in waiting

    found = (await client.get("/chats/contacts?q=meera")).text
    assert "Meera Iyer" in found and "Rahul" not in found

    everyone = (await client.get("/chats/contacts?show_all=true")).text
    assert "just_a_fan" in everyone and "Only commented" in everyone and "Blocked" in everyone
    assert "Demo Visitor" not in everyone

    dash = await client.get("/chats/dash")
    assert 'href="/chats/contacts"' in dash.text
