"""Regression tests: Viewer write-block, safe redirects, rotated-cookie persistence."""

import httpx
from tests.helpers import web_login


async def _bootstrap_admin(client: httpx.AsyncClient) -> None:
    await web_login(client, "secadmin")


async def test_viewer_cannot_mutate_but_can_manage_own_followups(
    client: httpx.AsyncClient,
) -> None:
    await _bootstrap_admin(client)
    client.cookies.clear()
    await web_login(client, "viewer1", "Viewer")

    for path, data in [
        ("/web/crm/customers", {"name": "X"}),
        ("/web/inbox/reply", {"kind": "contact", "selected_id": "1", "text": "hi"}),
        ("/web/channels/approvals/1", {}),
        ("/web/cms/blog", {"title": "x"}),
        ("/web/cms/settings", {"brand_name": "x"}),
    ]:
        resp = await client.post(path, data=data, follow_redirects=False)
        assert resp.status_code == 403, (path, resp.status_code)

    own = await client.post(
        "/web/follow-ups/quick-add",
        data={"text": "Call Priya tomorrow 10am", "return_to": "/my-day/follow-ups"},
        follow_redirects=False,
    )
    assert own.status_code == 303


async def test_rotated_tokens_survive_redirect_responses(client: httpx.AsyncClient) -> None:
    await _bootstrap_admin(client)
    old_refresh = client.cookies.get("hg_refresh_token")
    client.cookies.delete("hg_access_token")  # simulate an expired access token

    resp = await client.post(
        "/web/follow-ups/quick-add",
        data={"text": "Ping vendor tomorrow 11am", "return_to": "/my-day/follow-ups"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "hg_access_token" in resp.headers.get("set-cookie", "")
    assert client.cookies.get("hg_refresh_token") != old_refresh

    # The rotated session keeps working (no reuse-detection lockout).
    page = await client.get("/my-day/follow-ups", follow_redirects=False)
    assert page.status_code == 200


async def test_two_tabs_refreshing_at_once_stay_signed_in(client: httpx.AsyncClient) -> None:
    # A browser restoring several tabs sends the same expired-access cookie set in parallel.
    await _bootstrap_admin(client)
    stale = client.cookies["hg_refresh_token"]

    async def open_page(refresh: str) -> httpx.Response:
        client.cookies.clear()
        client.cookies.set("hg_refresh_token", refresh)
        return await client.get("/my-day/follow-ups", follow_redirects=False)

    tab_a = await open_page(stale)
    tab_b = await open_page(stale)
    assert (tab_a.status_code, tab_b.status_code) == (200, 200)

    # Both rotated sessions keep refreshing later on.
    for tab in (tab_a, tab_b):
        assert (await open_page(tab.cookies["hg_refresh_token"])).status_code == 200


async def test_logged_out_token_gets_no_reuse_grace(client: httpx.AsyncClient) -> None:
    await _bootstrap_admin(client)
    refresh = client.cookies["hg_refresh_token"]
    assert (await client.post("/logout", follow_redirects=False)).status_code == 303

    client.cookies.clear()
    client.cookies.set("hg_refresh_token", refresh)
    page = await client.get("/my-day/follow-ups", follow_redirects=False)
    assert page.status_code == 303
    assert page.headers["location"].startswith("/login")
