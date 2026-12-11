"""Integration tests for workspace_ops/auth fixes: visibility, validation, reminders, team."""

from datetime import UTC, datetime, timedelta

import httpx
from app.workers.settings import run_sweep_due_followups
from fastapi import FastAPI

API = "/api/v1"


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict[str, str]:
    resp = await client.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _setup(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, str], int, int]:
    await client.post(f"{API}/auth/register", json={"username": "boss", "password": "Password!1"})
    admin = await _login(client, "boss", "Password!1")
    agent = await client.post(
        f"{API}/users",
        headers=admin,
        json={"username": "agent", "password": "Password!1", "role": "Agent"},
    )
    viewer = await client.post(
        f"{API}/users",
        headers=admin,
        json={"username": "viewer", "password": "Password!1", "role": "Viewer"},
    )
    return (
        admin,
        await _login(client, "agent", "Password!1"),
        agent.json()["id"],
        viewer.json()["id"],
    )


async def test_followup_visibility_validation_and_edit(client: httpx.AsyncClient) -> None:
    admin, agent, agent_id, viewer_id = await _setup(client)

    mine = await client.post(f"{API}/follow-ups", headers=admin, json={"title": "Admin secret"})
    assert mine.status_code == 201
    fu_id = mine.json()["id"]

    # Agents cannot see, search or act on someone else's follow-up, even with mine_only=false.
    listing = await client.get(f"{API}/follow-ups?mine_only=false&status_filter=all", headers=agent)
    assert listing.json()["total"] == 0
    stats = await client.get(f"{API}/follow-ups/stats?mine_only=false", headers=agent)
    assert stats.json()["total"] == 0
    search = await client.get(f"{API}/search?q=secret", headers=agent)
    assert not [h for h in search.json() if h["entity_type"] == "follow_up"]
    act = await client.post(
        f"{API}/follow-ups/{fu_id}/action", headers=agent, json={"action": "done"}
    )
    assert act.status_code == 404

    # Assignees must be active Admin/Agent users.
    bad = await client.post(
        f"{API}/follow-ups", headers=admin, json={"title": "x", "assigned_to_id": viewer_id}
    )
    assert bad.status_code == 422
    assigned = await client.post(
        f"{API}/follow-ups",
        headers=admin,
        json={"title": "For agent", "assigned_to_id": agent_id, "related_url": "javascript:x"},
    )
    assert assigned.json()["related_url"] == ""
    assert (await client.get(f"{API}/follow-ups", headers=agent)).json()["total"] == 1

    # Offsets are normalised to UTC and returned with an explicit offset.
    edit = await client.patch(
        f"{API}/follow-ups/{fu_id}",
        headers=admin,
        json={"title": "Renamed", "due_at": "2030-01-01T10:00:00+05:30"},
    )
    assert edit.status_code == 200
    assert edit.json()["title"] == "Renamed"
    assert datetime.fromisoformat(edit.json()["due_at"]) == datetime(2030, 1, 1, 4, 30, tzinfo=UTC)

    # Snooze counts from now, so an overdue item stops being overdue.
    past = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    await client.patch(f"{API}/follow-ups/{fu_id}", headers=admin, json={"due_at": past})
    snoozed = await client.post(
        f"{API}/follow-ups/{fu_id}/action",
        headers=admin,
        json={"action": "snooze", "snooze_minutes": 60},
    )
    assert datetime.fromisoformat(snoozed.json()["due_at"]) > datetime.now(UTC)

    # Recurring item: completing spawns exactly one next occurrence; completing twice is rejected.
    rec = await client.post(
        f"{API}/follow-ups",
        headers=admin,
        json={"title": "Daily report", "recurrence": "daily", "due_at": past},
    )
    rid = rec.json()["id"]
    done = await client.post(
        f"{API}/follow-ups/{rid}/action", headers=admin, json={"action": "done"}
    )
    assert done.status_code == 200
    again = await client.post(
        f"{API}/follow-ups/{rid}/action", headers=admin, json={"action": "done"}
    )
    assert again.status_code == 422
    nxt = (
        await client.get(f"{API}/follow-ups?q=Daily+report&status_filter=pending", headers=admin)
    ).json()["items"]
    assert len(nxt) == 1 and datetime.fromisoformat(nxt[0]["due_at"]) > datetime.now(UTC)

    deleted = await client.delete(f"{API}/follow-ups/{fu_id}", headers=admin)
    assert deleted.status_code == 204
    audit = await client.get(f"{API}/ops/audit", headers=admin)
    assert any(a["action"] == "followup.delete" for a in audit.json()["items"])

    # Oversized page_size is a 422, not a 500.
    assert (await client.get(f"{API}/follow-ups?page_size=500", headers=admin)).status_code == 422


async def test_channels_get_or_create(client: httpx.AsyncClient) -> None:
    admin, *_ = await _setup(client)
    first = await client.post(
        f"{API}/follow-ups/channels", headers=admin, json={"name": "WhatsApp"}
    )
    dup = await client.post(f"{API}/follow-ups/channels", headers=admin, json={"name": "whatsapp"})
    assert first.status_code == dup.status_code == 201
    assert first.json()["id"] == dup.json()["id"]
    cid = first.json()["id"]
    await client.post(f"{API}/follow-ups/channels/{cid}/toggle", headers=admin)
    assert (await client.get(f"{API}/follow-ups/channels", headers=admin)).json() == []
    inactive = await client.post(
        f"{API}/follow-ups", headers=admin, json={"title": "x", "channel_id": cid}
    )
    assert inactive.status_code == 422


async def test_mark_read_empty_list_marks_nothing(client: httpx.AsyncClient) -> None:
    admin, *_ = await _setup(client)
    await client.post(f"{API}/follow-ups", headers=admin, json={"title": "ping"})
    before = (await client.get(f"{API}/notifications/unread-count", headers=admin)).json()
    assert before["unread_count"] >= 1
    await client.post(f"{API}/notifications/read", headers=admin, json={"ids": []})
    after = (await client.get(f"{API}/notifications/unread-count", headers=admin)).json()
    assert after == before
    filtered = await client.get(f"{API}/notifications?category=nope", headers=admin)
    assert filtered.json()["total"] == 0


async def test_sweep_honours_remind_before_and_creator_fallback(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    admin, *_ = await _setup(client)
    soon = (datetime.now(UTC) + timedelta(minutes=20)).isoformat()
    later = (datetime.now(UTC) + timedelta(hours=5)).isoformat()
    early = await client.post(
        f"{API}/follow-ups",
        headers=admin,
        json={"title": "Early", "due_at": soon, "remind_before_minutes": 30},
    )
    await client.post(
        f"{API}/follow-ups",
        headers=admin,
        json={"title": "Later", "due_at": later, "remind_before_minutes": 30},
    )
    async with test_app.state.session_factory() as session:
        result = await run_sweep_due_followups(session, realtime=test_app.state.realtime_hub)
    assert "notified 1" in result
    async with test_app.state.session_factory() as session:
        assert "notified 0" in await run_sweep_due_followups(
            session, realtime=test_app.state.realtime_hub
        )
    notifs = (await client.get(f"{API}/notifications?category=follow_up", headers=admin)).json()
    assert any(n["title"] == "Coming up: Early" for n in notifs["items"])
    assert early.json()["id"]


async def test_admin_cannot_lock_themselves_out(client: httpx.AsyncClient) -> None:
    admin, _agent, agent_id, _ = await _setup(client)
    me = (await client.get(f"{API}/auth/me", headers=admin)).json()
    demote = await client.patch(f"{API}/users/{me['id']}", headers=admin, json={"role": "Viewer"})
    assert demote.status_code == 403
    off = await client.patch(f"{API}/users/{me['id']}", headers=admin, json={"is_active": False})
    assert off.status_code == 403
    reset = await client.patch(
        f"{API}/users/{agent_id}", headers=admin, json={"password": "NewPass!23"}
    )
    assert reset.status_code == 200
    await _login(client, "agent", "NewPass!23")
    dup = await client.post(
        f"{API}/users", headers=admin, json={"username": "AGENT", "password": "Password!1"}
    )
    assert dup.status_code == 409
    users = (await client.get(f"{API}/users", headers=admin)).json()
    assert users["total"] == len(users["items"])
