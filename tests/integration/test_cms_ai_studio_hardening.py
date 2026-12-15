"""Regression tests for CMS / hello_guy_ai / creative_studio audit fixes."""

import json
from typing import Any

import httpx
import respx
from app.modules.cms.models.cms_models import BlogPost, Project
from app.modules.hello_guy_ai.models.ai_models import AIConfig, Message, Run, Thread
from app.modules.hello_guy_ai.repositories.ai_repository import MessageRepository
from fastapi import FastAPI
from sqlalchemy import update

PW = "StrongPassword!123"


async def _login(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"username": username, "password": PW})
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _admin(client: httpx.AsyncClient) -> dict[str, str]:
    await client.post("/api/v1/auth/register", json={"username": "boss", "password": PW})
    headers = await _login(client, "boss")
    await client.patch("/api/v1/ai/console/settings", headers=headers, json={"ai_enabled": True})
    return headers


async def _user(
    client: httpx.AsyncClient, admin: dict[str, str], name: str, role: str
) -> tuple[dict[str, str], int]:
    r = await client.post(
        "/api/v1/auth/register",
        headers=admin,
        json={"username": name, "password": PW, "role": role},
    )
    assert r.status_code == 201, r.text
    return await _login(client, name), r.json()["id"]


async def _exec(app: FastAPI, stmt: Any) -> None:
    async with app.state.session_factory() as session:
        await session.execute(stmt)
        await session.commit()


async def test_cms_public_gating_and_studio_reads(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    admin = await _admin(client)

    blog = await client.post(
        "/api/v1/cms/studio/blog",
        headers=admin,
        json={"title": "Draft Post", "content": "body", "is_published": False},
    )
    slug = blog.json()["slug"]
    # Unpublished posts accept no engagement and stay hidden publicly.
    assert (await client.post(f"/api/v1/cms/public/blog/{slug}/like")).status_code == 404
    assert (await client.get(f"/api/v1/cms/public/blog/{slug}/engagement")).status_code == 404
    # ...but the studio list shows drafts.
    studio_blog = await client.get("/api/v1/cms/studio/blog", headers=admin)
    assert [p["slug"] for p in studio_blog.json()] == [slug]

    # Duplicate solution slug -> 409, not a 500 IntegrityError.
    body = {"title": "AI CRM", "slug": "ai-crm"}
    assert (
        await client.post("/api/v1/cms/studio/solutions", headers=admin, json=body)
    ).status_code == 201
    assert (
        await client.post("/api/v1/cms/studio/solutions", headers=admin, json=body)
    ).status_code == 409

    # Inactive project detail is hidden.
    proj = await client.post(
        "/api/v1/cms/studio/projects", headers=admin, json={"title": "Old Work"}
    )
    await _exec(test_app, update(Project).values(is_active=False))
    assert (
        await client.get(f"/api/v1/cms/public/projects/{proj.json()['slug']}")
    ).status_code == 404

    # Newly exposed public sections.
    for path in ("skills", "testimonials", "videos", "workflow-steps"):
        assert (await client.get(f"/api/v1/cms/public/{path}")).json() == []
    about = await client.get("/api/v1/cms/public/about")
    assert about.status_code == 200 and set(about.json()) == {"profile", "stats", "blocks"}

    # Published post: comment shows up in engagement.
    await _exec(test_app, update(BlogPost).values(is_published=True))
    c = await client.post(
        f"/api/v1/cms/public/blog/{slug}/comments", json={"author_name": "Ann", "body": "Nice"}
    )
    assert c.status_code == 201
    eng = (await client.get(f"/api/v1/cms/public/blog/{slug}/engagement")).json()
    assert [x["body"] for x in eng["comments"]] == ["Nice"]

    # Maintenance: public + engagement blocked, studio still usable to switch it off.
    put = await client.put(
        "/api/v1/cms/studio/settings", headers=admin, json={"maintenance_mode": True}
    )
    assert put.status_code == 200
    assert (await client.get("/api/v1/cms/public/site-config")).status_code == 503
    assert (await client.post(f"/api/v1/cms/public/blog/{slug}/like")).status_code == 503
    studio_cfg = await client.get("/api/v1/cms/studio/settings", headers=admin)
    assert studio_cfg.status_code == 200 and studio_cfg.json()["maintenance_mode"] is True


async def test_ai_thread_isolation_failed_config_and_permissions(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    admin = await _admin(client)
    viewer, _ = await _user(client, admin, "vic", "Viewer")

    # No LLM model configured: run fails cleanly instead of locking the thread as "queued".
    thread = (await client.post("/api/v1/ai/threads", headers=viewer, json={})).json()
    for _ in range(2):
        sent = await client.post(
            f"/api/v1/ai/threads/{thread['id']}/messages", headers=viewer, json={"content": "hi"}
        )
        assert sent.status_code == 200, sent.text
        assert sent.json()["run"]["status"] == "failed"
    run_id = sent.json()["run"]["id"]

    # Resume of a non-paused run -> 409.
    assert (
        await client.post(f"/api/v1/ai/runs/{run_id}/resume", headers=viewer, json={"answers": {}})
    ).status_code == 409

    # Ownerless thread (website/channel) is not readable by non-admins.
    async with test_app.state.session_factory() as session:
        orphan = Thread(agent_id="sales_assistant", user_id=None, source="website")
        session.add(orphan)
        await session.commit()
        orphan_id = orphan.id
    assert (
        await client.get(f"/api/v1/ai/threads/{orphan_id}/messages", headers=viewer)
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/ai/threads/{orphan_id}/messages", headers=admin)
    ).status_code == 200

    # Another user's run stream is forbidden.
    other, _ = await _user(client, admin, "otto", "Agent")
    assert (await client.get(f"/api/v1/ai/runs/{run_id}/stream", headers=other)).status_code == 403

    # Analytics is staff-only.
    assert (await client.get("/api/v1/ai/console/analytics", headers=viewer)).status_code == 403
    assert (await client.get("/api/v1/ai/console/analytics", headers=other)).status_code == 200

    # Trigger validation: bad cron, unknown agent -> 422/404 instead of 500.
    base = {"name": "t1", "agent_id": "sales_assistant", "prompt_template": "x"}
    bad_cron = await client.post(
        "/api/v1/ai/console/triggers", headers=admin, json={**base, "cron_expr": "nope"}
    )
    assert bad_cron.status_code == 422
    bad_agent = await client.post(
        "/api/v1/ai/console/triggers", headers=admin, json={**base, "agent_id": "ghost"}
    )
    assert bad_agent.status_code == 404
    assert (
        await client.post("/api/v1/ai/console/triggers", headers=admin, json=base)
    ).status_code == 201
    assert (
        await client.post("/api/v1/ai/console/triggers", headers=admin, json=base)
    ).status_code == 409


async def test_ai_daily_quota_and_human_mode(client: httpx.AsyncClient, test_app: FastAPI) -> None:
    admin = await _admin(client)
    thread = (await client.post("/api/v1/ai/threads", headers=admin, json={})).json()

    await _exec(test_app, update(AIConfig).values(daily_token_limit_per_user=100))
    async with test_app.state.session_factory() as session:
        session.add(
            Run(
                thread_id=thread["id"],
                agent_id="sales_assistant",
                status="succeeded",
                prompt_tokens=150,
            )
        )
        await session.commit()
    over = await client.post(
        f"/api/v1/ai/threads/{thread['id']}/messages", headers=admin, json={"content": "hi"}
    )
    assert over.status_code == 422
    assert over.json()["error"]["code"] == "ai.daily_quota_exceeded"

    await _exec(test_app, update(Thread).values(human_mode=True))
    busy = await client.post(
        f"/api/v1/ai/threads/{thread['id']}/messages", headers=admin, json={"content": "hi"}
    )
    assert busy.status_code == 409
    msgs = await client.get(f"/api/v1/ai/threads/{thread['id']}/messages", headers=admin)
    assert msgs.json() == []  # rejected messages are not persisted


@respx.mock
async def test_ai_runner_rejects_tools_outside_agent_whitelist(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    admin = await _admin(client)
    await client.post(
        "/api/v1/ai/console/models",
        headers=admin,
        json={"name": "m", "model_id": "gpt-4o-mini", "api_key": "sk-x", "is_default": True},
    )
    # project_planner has no create_google_doc tool.
    thread = (
        await client.post("/api/v1/ai/threads", headers=admin, json={"agent_id": "project_planner"})
    ).json()
    call = {
        "id": "c1",
        "type": "function",
        "function": {"name": "create_google_doc", "arguments": json.dumps({"name": "x"})},
    }
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(
                200, json={"choices": [{"message": {"content": "", "tool_calls": [call]}}]}
            ),
            httpx.Response(200, json={"choices": [{"message": {"content": "done"}}]}),
        ]
    )
    sent = await client.post(
        f"/api/v1/ai/threads/{thread['id']}/messages", headers=admin, json={"content": "go"}
    )
    assert sent.json()["run"]["status"] == "succeeded"
    msgs = (await client.get(f"/api/v1/ai/threads/{thread['id']}/messages", headers=admin)).json()
    tool_msg = next(m for m in msgs if m["role"] == "tool")
    assert "Unknown tool" in tool_msg["content"]


async def test_message_window_returns_latest_messages(
    client: httpx.AsyncClient, test_app: FastAPI
) -> None:
    admin = await _admin(client)
    thread = (await client.post("/api/v1/ai/threads", headers=admin, json={})).json()
    async with test_app.state.session_factory() as session:
        session.add_all(
            [Message(thread_id=thread["id"], role="user", content=f"m{i}") for i in range(5)]
        )
        await session.commit()
        window = await MessageRepository(session).list_for_thread(thread["id"], limit=2)
    assert [m.content for m in window] == ["m3", "m4"]


async def test_studio_idea_double_approve_and_param_validation(client: httpx.AsyncClient) -> None:
    admin = await _admin(client)
    idea = (await client.post("/api/v1/studio/ideas", headers=admin, json={"title": "Hook"})).json()
    assert (
        await client.post(f"/api/v1/studio/ideas/{idea['id']}/approve?kind=bogus", headers=admin)
    ).status_code == 422
    assert (
        await client.post(f"/api/v1/studio/ideas/{idea['id']}/approve", headers=admin)
    ).status_code == 200
    assert (
        await client.post(f"/api/v1/studio/ideas/{idea['id']}/approve", headers=admin)
    ).status_code == 409
    assert len((await client.get("/api/v1/studio/assets", headers=admin)).json()) == 1
