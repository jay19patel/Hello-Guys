"""Integration tests for Phase 1: auth_identity & workspace_ops."""

from datetime import timedelta

import httpx
import pytest
from app.modules.auth_identity.services import auth_service
from tests.helpers import auth_headers, web_login


async def _bootstrap_admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    return await auth_headers(client, "admin")


async def test_auth_bootstrap_refresh_and_rbac(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await _bootstrap_admin_headers(client)

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "admin"

    # Password sign-in and self-registration are gone.
    for path in ("login", "token", "register"):
        gone = await client.post(f"/api/v1/auth/{path}", json={"username": "a", "password": "b"})
        assert gone.status_code == 404

    # Only an Admin can invite; the invited person has no session until they use Google.
    assert (await client.post("/api/v1/users", json={"email": "a@x.in"})).status_code == 401
    agent_resp = await client.post(
        "/api/v1/users", headers=headers, json={"email": "Agent1@X.in", "role": "Agent"}
    )
    assert agent_resp.status_code == 201
    assert agent_resp.json()["email"] == "agent1@x.in"

    # Refresh token rotation + reuse protection.
    await web_login(client, "agent1", "Agent")
    refresh_1 = client.cookies["hg_refresh_token"]
    client.cookies.clear()
    rotated = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert rotated.status_code == 200
    assert rotated.json()["refresh_token"] != refresh_1

    # A parallel request with the just-rotated refresh_1 (another tab) still gets in.
    parallel = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert parallel.status_code == 200

    # Reusing refresh_1 after the grace window is theft: 401 and every session dies.
    monkeypatch.setattr(auth_service, "REFRESH_REUSE_GRACE", timedelta(0))
    reused = await client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert reused.status_code == 401
    for pair in (rotated, parallel):
        dead = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": pair.json()["refresh_token"]}
        )
        assert dead.status_code == 401


async def test_workspace_followups_briefs_notifications_and_portal(
    client: httpx.AsyncClient,
) -> None:
    headers = await _bootstrap_admin_headers(client)

    # Hinglish quick-add parsing.
    qa = await client.post(
        "/api/v1/follow-ups/quick-add",
        headers=headers,
        json={"text": "kal shaam urgent call client for proposal"},
    )
    assert qa.status_code == 201
    fu = qa.json()
    assert fu["kind"] == "call"
    assert fu["priority"] == "urgent"
    assert fu["due_at"] is not None

    done = await client.post(
        f"/api/v1/follow-ups/{fu['id']}/action",
        headers=headers,
        json={"action": "done"},
    )
    assert done.status_code == 200
    assert done.json()["status"] == "done"

    # Brief creation + CSV export.
    brief = await client.post(
        "/api/v1/briefs/generate",
        headers=headers,
        json={
            "title": "=Daily Sales Prep",
            "summary": "Key highlights",
            "key_points": ["Follow up with Acme"],
        },
    )
    assert brief.status_code == 201
    csv_resp = await client.get("/api/v1/briefs/export.csv", headers=headers)
    assert csv_resp.status_code == 200
    assert "'=Daily Sales Prep" in csv_resp.text

    # Portal summary & notification count (creation emitted a notification).
    portal = await client.get("/api/v1/portal", headers=headers)
    assert portal.status_code == 200
    assert portal.json()["unread_notifications"] >= 1
    assert "workspace_metrics" in portal.json()["modules"]

    # Notifications list + mark read.
    notifs = await client.get("/api/v1/notifications", headers=headers)
    assert notifs.status_code == 200
    assert notifs.json()["total"] >= 1

    # Follow-up KPI stats + Cmd+K search.
    stats = await client.get("/api/v1/follow-ups/stats", headers=headers)
    assert stats.status_code == 200
    assert stats.json()["done"] >= 1

    search = await client.get("/api/v1/search?q=proposal", headers=headers)
    assert search.status_code == 200
    assert any(hit["entity_type"] == "follow_up" for hit in search.json())

    # Ops: trigger background job, inspect telemetry stats & schedulers.
    trig = await client.post(
        "/api/v1/ops/jobs/trigger",
        headers=headers,
        json={"job_name": "ping_worker"},
    )
    assert trig.status_code == 201
    assert trig.json()["status"] == "success"

    job_stats = await client.get("/api/v1/ops/jobs/stats", headers=headers)
    assert job_stats.status_code == 200
    assert job_stats.json()["success"] >= 1

    schedulers = await client.get("/api/v1/ops/schedulers", headers=headers)
    assert schedulers.status_code == 200
    assert any(
        s["key"] == "ping_worker" and s["last_status"] == "success" for s in schedulers.json()
    )
