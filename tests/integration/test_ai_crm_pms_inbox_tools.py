"""AI agent tools for CRM, projects and the inbox, run through the real tool registry.

Tools take names instead of ids, never duplicate records, act with the person's own role,
and never send a message before the person has said yes in a new chat message.
"""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from app.core.permissions import UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.channels.models.channel_models import (
    ChannelAccount,
    ChannelContact,
    ChannelMessage,
)
from app.modules.channels.providers.senders import OutboundSendResult, TelegramSender
from app.modules.crm.models.crm_models import Activity, Customer, Proposal
from app.modules.google_workspace.services.gmail_service import GmailService
from app.modules.hello_guy_ai.dependencies import build_call_services
from app.modules.hello_guy_ai.engine.agent_registry import DEFAULT_AGENT_BLUEPRINTS
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext, ToolRegistry
from app.modules.hello_guy_ai.models.ai_models import Message, Thread
from app.modules.workspace_ops.models.notification import GlobalNotification
from fastapi import FastAPI
from sqlalchemy import select
from tests.helpers import app_of, auth_headers


async def _user(uow: SQLAlchemyUnitOfWork, username: str, role: UserRole, name: str = "") -> int:
    user = User(username=username, email=f"{username}@example.com", role=role.value, full_name=name)
    uow.session.add(user)
    await uow.session.commit()
    return user.id


async def _registry(app: FastAPI, uow: SQLAlchemyUnitOfWork, user_id: int) -> ToolRegistry:
    """The same wiring as a live AI call."""
    meeting, _speech = await build_call_services(
        uow,
        cipher=app.state.cipher,
        cache=app.state.cache,
        realtime=app.state.realtime_hub,
        http=app.state.external_http,
        event_bus=app.state.event_bus,
        user_id=user_id,
    )
    return meeting._chat._runner._tools  # type: ignore[attr-defined]


class Caller:
    def __init__(self, tools: ToolRegistry, user_id: int, thread_id: str = "t") -> None:
        self.tools, self.user_id, self.thread_id = tools, user_id, thread_id

    async def __call__(self, tool_name: str, /, **args: Any) -> Any:
        tool = self.tools.get(tool_name)
        assert tool is not None, tool_name
        ctx = ToolContext(
            user_id=self.user_id, agent_id="sales_assistant", thread_id=self.thread_id, run_id="r"
        )
        return await tool.execute(ctx, args)


async def test_every_agent_tool_is_registered(client: httpx.AsyncClient) -> None:
    app = app_of(client)
    async with SQLAlchemyUnitOfWork(app.state.session_factory) as uow:
        tools = await _registry(app, uow, await _user(uow, "boss", UserRole.ADMIN))
        missing = {
            (bp.agent_id, name)
            for bp in DEFAULT_AGENT_BLUEPRINTS
            for name in bp.allowed_tools
            if tools.get(name) is None
        }
    assert missing == set()


async def test_crm_by_name_without_duplicates(client: httpx.AsyncClient) -> None:
    app = app_of(client)
    async with SQLAlchemyUnitOfWork(app.state.session_factory) as uow:
        boss = await _user(uow, "boss", UserRole.ADMIN)
        call = Caller(await _registry(app, uow, boss), boss)

        first = await call("create_customer", name="Acme Corp")
        again = await call("create_customer", name="acme corp")
        assert first.ok and first.data["created"]
        assert again.ok and not again.data["created"] and again.data["id"] == first.data["id"]

        deal = await call(
            "create_opportunity",
            customer="Acme Corp",
            title="Website revamp",
            estimated_value=50000,
        )
        twin = await call("create_opportunity", customer_name="Acme Corp", title="website revamp")
        assert deal.ok and twin.ok and twin.data["already_existed"]
        assert twin.data["id"] == deal.data["id"]

        yesterday = (date.today() - timedelta(days=1)).isoformat()
        moved = await call("update_opportunity", deal="Acme Corp", next_follow_up=yesterday)
        assert moved.ok, moved.error
        due = await call("deals_needing_attention")
        assert [d["title"] for d in due.data["follow_up_due"]] == ["Website revamp"]

        won = await call("update_opportunity_status", deal="Website revamp", status="closed won")
        assert won.ok and won.data["status"] == "won" and won.data["won_value"] == "50000.00"

        assert (await call("add_crm_note", customer="acme", text="Call went well")).ok
        est = await call(
            "save_estimate",
            deal=str(deal.data["id"]),
            hourly_rate=1000,
            line_items=[{"name": "Design", "hours": 10}, {"name": "Build", "hours": 30}],
        )
        assert est.ok, est.error
        assert est.data["total_amount"] == "40000"

        profile = await call("get_customer", customer="Acme Corp")
        assert profile.ok
        assert [d["status"] for d in profile.data["deals"]] == ["won"]
        assert any(a["text"] == "Call went well" for a in profile.data["recent_activity"])

        # Two customers match "Acme": the tool asks instead of guessing.
        await call("create_customer", name="Acme Labs", email="hi@acmelabs.io")
        vague = await call("get_customer", customer="Acme")
        assert not vague.ok and "Several customers" in vague.error

    async with app.state.session_factory() as s:
        proposal = (await s.execute(select(Proposal))).scalar_one()
        assert "Design: 10 h" in proposal.notes
        assert len((await s.execute(select(Customer))).scalars().all()) == 2


async def test_projects_assign_by_name_and_respect_visibility(client: httpx.AsyncClient) -> None:
    app = app_of(client)
    async with SQLAlchemyUnitOfWork(app.state.session_factory) as uow:
        boss = await _user(uow, "boss", UserRole.ADMIN, "Jay Boss")
        priya = await _user(uow, "priya", UserRole.AGENT, "Priya Shah")
        viewer = await _user(uow, "vic", UserRole.VIEWER, "Vic Viewer")
        tools = await _registry(app, uow, boss)
        as_boss, as_priya, as_viewer = (
            Caller(tools, boss),
            Caller(tools, priya),
            Caller(tools, viewer),
        )

        await as_boss("create_opportunity", customer_name="Acme Corp", title="Website revamp")
        project = await as_boss(
            "create_project", name="Acme Website", deal="Website revamp", milestones=["Design"]
        )
        assert project.ok, project.error
        assert project.data["customer_id"] is not None
        assert (await as_boss("create_project", name="acme website")).data["already_existed"]
        assert (await as_boss("create_project", name="Internal Tool")).ok

        yesterday = (date.today() - timedelta(days=1)).isoformat()
        task = await as_boss(
            "create_task",
            project="Acme Website",
            title="Homepage",
            assignee="Priya",
            due_date=yesterday,
            milestone="Design",
        )
        assert task.ok, task.error
        assert task.data["assignee"] == "Priya Shah"
        assert (await as_boss("create_task", project="Acme Website", title="homepage")).data[
            "already_existed"
        ]

        late = await as_boss("list_tasks", assignee="Priya", overdue_only=True)
        assert [t["title"] for t in late.data["tasks"]] == ["Homepage"]
        assert late.data["tasks"][0]["late"]

        # Priya was made a member by getting the task, and sees only that project.
        seen = await as_priya("list_projects")
        assert [p["name"] for p in seen.data] == ["Acme Website"]
        hidden = await as_priya("get_project", project="Internal Tool")
        assert not hidden.ok
        moved = await as_priya("update_task", task="Homepage", status="in progress")
        assert moved.ok and moved.data["status"] == "working"
        assert (await as_priya("log_time", task="Homepage", hours=2, note="hero")).ok

        blocked = await as_viewer("create_task", project="Acme Website", title="Nope")
        assert not blocked.ok and "view-only" in blocked.error

        done = await as_boss(
            "update_milestone", milestone="Design", project="Acme Website", done=True
        )
        assert done.ok and done.data["done"]
        detail = await as_boss("get_project", project="Acme Website")
        assert detail.data["members"] and "Priya Shah" in detail.data["members"]
        assert detail.data["workload"][0]["person"] == "Priya Shah"
        assert detail.data["hours_spent"] == "2.00"


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    async def fake_telegram(self: Any, *, contact: Any, text: str, **_: Any) -> OutboundSendResult:
        out.append((contact.name, text))
        return OutboundSendResult(external_message_id=f"tg_{len(out)}")

    async def fake_email(self: Any, message: Any) -> str:
        out.append((message.to[0], message.text))
        return "gmail-id"

    async def has_scope(self: Any, scope: str) -> bool:
        return True

    monkeypatch.setattr(TelegramSender, "send_text", fake_telegram)
    monkeypatch.setattr(GmailService, "send_email", fake_email)
    monkeypatch.setattr(GmailService, "has_scope", has_scope)
    return out


async def test_inbox_waits_for_a_yes_before_sending(
    client: httpx.AsyncClient, sent: list[tuple[str, str]]
) -> None:
    app = app_of(client)
    now = datetime.now(UTC)
    async with SQLAlchemyUnitOfWork(app.state.session_factory) as uow:
        s = uow.session
        boss = await _user(uow, "boss", UserRole.ADMIN, "Jay Boss")
        priya = await _user(uow, "priya", UserRole.AGENT, "Priya Shah")
        viewer = await _user(uow, "vic", UserRole.VIEWER)
        tg = ChannelAccount(platform="telegram", name="Studio TG", external_account_id="bot1")
        wa = ChannelAccount(platform="whatsapp", name="Studio WA", external_account_id="pn1")
        s.add_all([tg, wa])
        await s.flush()
        ravi = ChannelContact(account_id=tg.id, external_user_id="555", name="Ravi Kumar")
        old = ChannelContact(account_id=wa.id, external_user_id="9199", name="Old Lead")
        s.add_all([ravi, old])
        await s.flush()
        s.add_all(
            [
                ChannelMessage(
                    account_id=tg.id,
                    contact_id=ravi.id,
                    external_message_id="in1",
                    direction="incoming",
                    text="Price for an app?",
                    created_at=now - timedelta(hours=2),
                ),
                ChannelMessage(
                    account_id=wa.id,
                    contact_id=old.id,
                    external_message_id="in2",
                    direction="incoming",
                    text="Hello?",
                    created_at=now - timedelta(days=3),
                ),
            ]
        )
        s.add(Customer(name="Meera Iyer", email="meera@example.com"))
        thread = Thread(agent_id="inbox_assistant", user_id=boss, title="chat")
        s.add(thread)
        await s.flush()
        s.add(Message(thread_id=thread.id, role="user", content="wish all contacts"))
        await s.commit()

        tools = await _registry(app, uow, boss)
        call = Caller(tools, boss, thread.id)

        waiting = await call("list_awaiting_replies")
        rows = {r["name"]: r for r in waiting.data["chats_waiting"]}
        assert rows["Ravi Kumar"]["can_reply_now"] and not rows["Old Lead"]["can_reply_now"]

        staged = await call("send_broadcast", audience="contacts", text="Happy New Year {name}!")
        assert staged.ok and staged.data["status"] == "waiting_for_confirmation"
        assert staged.data["recipients"] == ["Ravi Kumar"]
        assert "1 contacts skipped" in staged.data["notes"][0]
        assert staged.data["preview"] == "Happy New Year Ravi!"

        # Same turn: the AI cannot confirm its own preview.
        early = await call("confirm_pending_send")
        assert not early.ok and "Not confirmed yet" in early.error
        assert sent == []

        s.add(Message(thread_id=thread.id, role="user", content="yes send"))
        await s.commit()
        assert not (await Caller(tools, viewer, thread.id)("confirm_pending_send")).ok
        done = await call("confirm_pending_send")
        assert done.ok and done.data == {"sent": 1, "failed": 0, "failures": []}
        assert sent == [("Ravi Kumar", "Happy New Year Ravi!")]
        assert not (await call("confirm_pending_send")).ok  # never twice

        closed = await call("send_message", contact="Old Lead", text="Hi")
        assert not closed.ok and "24 hours" in closed.error

        # Email to customers, logged on the customer's timeline.
        assert (await call("send_broadcast", audience="customers", text="Dear {name}")).ok
        s.add(Message(thread_id=thread.id, role="user", content="haan bhej do"))
        await s.commit()
        assert (await call("confirm_pending_send")).data["sent"] == 1
        assert sent[-1] == ("meera@example.com", "Dear Meera")

        # Team wishes arrive as in-app notifications for everyone but the sender.
        assert (await call("send_broadcast", audience="team", text="Happy New Year team!")).ok
        s.add(Message(thread_id=thread.id, role="user", content="yes"))
        await s.commit()
        assert (await call("confirm_pending_send")).data["sent"] == 2

    async with app.state.session_factory() as s2:
        out = await s2.execute(select(ChannelMessage).where(ChannelMessage.direction == "outgoing"))
        assert [m.text for m in out.scalars()] == ["Happy New Year Ravi!"]
        notes = (await s2.execute(select(GlobalNotification))).scalars().all()
        announced = sorted(n.user_id for n in notes if n.category == "announcement")
        assert announced == sorted([priya, viewer])
        assert (
            await s2.execute(select(Activity).where(Activity.body.like("Email sent:%")))
        ).first()


def _llm(content: str = "", tool: str = "", **args: Any) -> httpx.Response:
    calls = (
        [
            {
                "id": f"c_{tool}",
                "type": "function",
                "function": {"name": tool, "arguments": json.dumps(args)},
            }
        ]
        if tool
        else []
    )
    message = {"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})}
    return httpx.Response(200, json={"choices": [{"message": message}]})


@respx.mock
async def test_yes_in_next_turn_sends_what_a_delegated_agent_prepared(
    client: httpx.AsyncClient, sent: list[tuple[str, str]]
) -> None:
    """General Assistant -> Inbox agent stages the wishes; the user's "yes" sends them."""
    app = app_of(client)
    admin = await auth_headers(client, "studioadmin")
    await client.patch("/api/v1/ai/console/settings", headers=admin, json={"ai_enabled": True})
    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={
            "name": "gpt-4o-mini",
            "model_id": "gpt-4o-mini",
            "api_base": "https://api.openai.com/v1",
            "api_key": "sk-test",
            "is_default": True,
        },
    )
    async with app.state.session_factory() as s:
        tg = ChannelAccount(platform="telegram", name="Studio TG", external_account_id="bot1")
        s.add(tg)
        await s.flush()
        ravi = ChannelContact(account_id=tg.id, external_user_id="555", name="Ravi Kumar")
        s.add(ravi)
        await s.flush()
        s.add(
            ChannelMessage(
                account_id=tg.id,
                contact_id=ravi.id,
                external_message_id="in1",
                direction="incoming",
                text="hi",
            )
        )
        await s.commit()

    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            _llm(tool="delegate_to_agent", agent_id="inbox_assistant", instruction="Wish contacts"),
            _llm(tool="send_broadcast", audience="contacts", text="Happy New Year {name}!"),
            # The inbox agent tries to confirm its own preview at once: refused.
            _llm(tool="confirm_pending_send"),
            _llm("Ready for 1 contact: 'Happy New Year Ravi!'. Shall I send it?"),
            _llm("Ready for 1 contact: 'Happy New Year Ravi!'. Shall I send it?"),
            _llm(tool="confirm_pending_send"),
            _llm("Sent to 1 contact."),
        ]
    )
    ask = {"mode": "general_assistant"}
    first = await client.post(
        "/api/v1/ai/meeting/ask", headers=admin, json={**ask, "message": "Wish all contacts"}
    )
    assert first.status_code == 200, first.text
    assert "Shall I send it?" in first.json()["dispatches"][0]["reply"]
    assert sent == []

    second = await client.post(
        "/api/v1/ai/meeting/ask",
        headers=admin,
        json={**ask, "message": "yes", "session_thread_id": first.json()["session_thread_id"]},
    )
    assert second.json()["dispatches"][0]["reply"] == "Sent to 1 contact."
    assert sent == [("Ravi Kumar", "Happy New Year Ravi!")]
