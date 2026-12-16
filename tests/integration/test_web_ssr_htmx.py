"""Integration tests for FastAPI Jinja2 SSR + HTMX dashboard UI and cookie auth."""

import httpx


async def test_unauthenticated_redirects_and_static_assets(client: httpx.AsyncClient) -> None:
    css = await client.get("/static/bento.css")
    assert css.status_code == 200
    assert "--accent" in css.text

    js = await client.get("/static/app.js")
    assert js.status_code == 200
    assert "executeHx" in js.text

    anon = await client.get("/", follow_redirects=False)
    assert anon.status_code == 303
    assert anon.headers["location"] == "/login"

    hx_anon = await client.get("/", headers={"HX-Request": "true"})
    assert hx_anon.status_code == 200
    assert hx_anon.headers["hx-redirect"] == "/login"


async def test_ssr_login_bootstrap_all_pages_and_htmx_mutations(
    client: httpx.AsyncClient,
) -> None:
    # 1. Login page prompts first-admin bootstrap when empty DB.
    login_get = await client.get("/login")
    assert login_get.status_code == 200
    assert "Create Admin" in login_get.text

    # 2. Submit bootstrap login form -> sets HttpOnly cookies and redirects to /.
    login_post = await client.post(
        "/login",
        data={
            "mode": "bootstrap",
            "username": "ssradmin",
            "email": "ssr@helloguys.local",
            "full_name": "SSR Admin",
            "password": "StrongPassword123!",
        },
        follow_redirects=False,
    )
    assert login_post.status_code == 303
    assert login_post.headers["location"] == "/"
    assert "hg_access_token" in client.cookies

    # 3. API calls from JS (e.g. Cmd+K search) authenticate automatically via HttpOnly cookie.
    me_resp = await client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "ssradmin"

    # 4. Perform HTMX partial mutations across Follow-ups, CRM, CMS, and Settings.
    fu_post = await client.post(
        "/web/follow-ups/quick-add",
        data={"text": "Call Priya tomorrow 10am urgent", "return_to": "/follow-ups"},
        headers={"HX-Request": "true"},
    )
    assert fu_post.status_code == 200
    assert fu_post.headers["hx-redirect"] == "/follow-ups"

    crm_post = await client.post(
        "/web/crm/customers",
        data={
            "name": "Priya Patel",
            "job_title": "Head of Growth",
            "email": "priya@acme.in",
            "company": "Acme",
            "industry": "SaaS",
            "country": "India",
            "lifecycle_stage": "vip",
            "tags": "Enterprise, AI",
        },
        headers={"HX-Request": "true"},
    )
    assert crm_post.status_code == 200
    assert crm_post.headers["hx-redirect"] == "/crm?tab=customers"

    pms_proj = await client.post(
        "/web/pms/projects",
        data={
            "name": "AI Portal Launch",
            "budget": "250000",
            "health": "on_track",
            "description": "FastAPI + HTMX Redesign",
        },
        headers={"HX-Request": "true"},
    )
    assert pms_proj.status_code == 200
    assert pms_proj.headers["hx-redirect"].startswith("/pms?project_id=")

    cms_post = await client.post(
        "/web/cms/solutions",
        data={"title": "AI Automation Suite", "summary": "FastAPI + LLM", "tech_stack": "Python"},
        headers={"HX-Request": "true"},
    )
    assert cms_post.status_code == 200
    assert cms_post.headers["hx-redirect"] == "/cms?tab=solutions"

    studio_post = await client.post(
        "/web/studio/assets/create",
        data={
            "title": "Product Launch Reel",
            "kind": "video",
            "fmt": "1080x1920",
            "script": "Hook line",
        },
        headers={"HX-Request": "true"},
    )
    assert studio_post.status_code == 200
    assert studio_post.headers["hx-redirect"] == "/studio"

    # Enable AI mode from the Hub switch so AI & Realtime Voice SSR routes are active below.
    toggle_resp = await client.post(
        "/web/hub/ai-toggle",
        data={"enabled": "1", "return_to": "/"},
        headers={"HX-Request": "true"},
    )
    assert toggle_resp.status_code == 200
    assert toggle_resp.headers["hx-redirect"] == "/"

    # 5. Verify Hub Portal, Core My Day/Overview, and all Module SSR pages render with DB data.
    pages = [
        ("/", "Hello Guy AI"),
        ("/", "Priya Patel"),
        ("/core", "Pipeline Funnel"),
        ("/core/today", "My Day"),
        ("/follow-ups", "Priya"),
        ("/follow-ups?status=pending&mine=true", "Action Queue"),
        ("/notifications", "Notification Center"),
        ("/notifications?state=unread", "Unread Only"),
        ("/ai/analytics", "Live Running Agents"),
        ("/ai/meeting", "Meeting with AI"),
        ("/agents", "Multi-Agent Studio"),
        ("/inbox", "Unified Inbox"),
        ("/crm", "Priya Patel"),
        ("/crm?tab=customers&stage=vip", "Head of Growth"),
        ("/pms?view=timeline", "Project Delivery Timeline"),
        ("/pms?view=board", "AI Portal Launch"),
        ("/cms?tab=solutions", "AI Automation Suite"),
        ("/studio", "Creative Studio"),
        ("/studio?tab=review", "Product Launch Reel"),
        ("/ops", "Ops, Jobs &amp; Briefs"),
        ("/channels", "Channels &amp; Webhooks"),
        ("/google", "Google Workspace"),
        ("/settings", "AI Chat LLM Provider (LiteLLM)"),
    ]
    for path, expected_snippet in pages:
        resp = await client.get(path)
        assert resp.status_code == 200, f"Failed SSR page {path}"
        assert expected_snippet in resp.text, f"Missing SSR content '{expected_snippet}' on {path}"

    live_runs = await client.get("/api/v1/ai/console/live-runs")
    assert live_runs.status_code == 200
    assert "runs" in live_runs.json()

    ai_dash = await client.get("/api/v1/ai/console/dashboard?period=7d")
    assert ai_dash.status_code == 200
    assert "total_runs" in ai_dash.json()

    # 6. Logout clears cookies.
    out = await client.post("/logout", follow_redirects=False)
    assert out.status_code == 303
    assert out.headers["location"] == "/login"
