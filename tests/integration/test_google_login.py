"""Google-only sign-in: who gets in, whose tokens are used, and what cannot be forged."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from app.modules.auth_identity.models.user import User
from app.modules.google_workspace.models import GoogleUserAccount
from sqlalchemy import select
from tests.helpers import app_of, connect_google, web_login

TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
PHOTO = "https://lh3.googleusercontent.com/a/me=s96-c"


@pytest.fixture(autouse=True)
def _google_client(client: httpx.AsyncClient) -> None:
    settings = app_of(client).state.settings
    settings.google_client_id = "cid"
    settings.google_client_secret = "secret"


async def _sign_in(
    client: httpx.AsyncClient,
    email: str,
    *,
    sub: str = "",
    verified: Any = True,
    refresh_token: str | None = "rt-1",  # noqa: S107
    next_url: str = "/",
    picture: str = PHOTO,
) -> httpx.Response:
    start = await client.get("/auth/google/login", params={"next": next_url})
    assert start.status_code == 303, start.text
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    tokens = {"access_token": f"at-{email}", "expires_in": 3600}
    if refresh_token:
        tokens["refresh_token"] = refresh_token
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=tokens))
    respx.get(USERINFO).mock(
        return_value=httpx.Response(
            200,
            json={
                "sub": sub or f"sub-{email}",
                "email": email,
                "email_verified": verified,
                "name": "Jay Patel",
                "picture": picture,
            },
        )
    )
    return await client.get(
        "/auth/google/callback", params={"code": "c", "state": query["state"][0]}
    )


async def _users(client: httpx.AsyncClient) -> list[User]:
    async with app_of(client).state.session_factory() as session:
        return list((await session.execute(select(User).order_by(User.id))).scalars().all())


@respx.mock
async def test_first_admin_invite_profile_and_disable(client: httpx.AsyncClient) -> None:
    first = await _sign_in(client, "boss@gmail.com")
    assert first.status_code == 303
    assert first.headers["location"] == "/profile"  # new people complete their details first
    assert "httponly" in first.headers["set-cookie"].lower()
    page = await client.get("/profile")
    assert PHOTO in page.text and "boss@gmail.com" in page.text and "Missing" not in page.text

    saved = await client.post(
        "/web/profile", data={"full_name": "Jay P", "phone": "98765", "job_title": "Founder"}
    )
    assert saved.status_code == 303
    assert "Founder" in (await client.get("/profile")).text

    # The refresh token is stored encrypted, under this user.
    async with app_of(client).state.session_factory() as session:
        acct = (await session.execute(select(GoogleUserAccount))).scalar_one()
    assert "rt-1" not in acct.refresh_token_encrypted
    assert app_of(client).state.cipher.decrypt(acct.refresh_token_encrypted) == "rt-1"

    # A stranger is refused and no account appears.
    client.cookies.clear()
    stranger = await _sign_in(client, "stranger@gmail.com")
    assert stranger.status_code == 200 and "not invited" in stranger.text
    assert "hg_access_token" not in client.cookies
    assert len(await _users(client)) == 1

    # Invited: gets in with the invited role. A later login keeps their edited name.
    await _sign_in(client, "boss@gmail.com")
    assert (await _users(client))[0].full_name == "Jay P"
    bad = await client.post("/web/settings/team", data={"email": "nope", "role": "Agent"})
    assert bad.status_code == 422
    invite = await client.post(
        "/web/settings/team", data={"email": "Asha@Gmail.com", "role": "Viewer"}
    )
    assert invite.status_code == 303
    assert "asha@gmail.com" in (await client.get("/settings/team")).text
    client.cookies.clear()
    asha = await _sign_in(client, "asha@gmail.com", next_url="/sales/dash")
    assert asha.headers["location"] == "/sales/dash"
    assert (await client.get("/settings/team")).status_code == 403
    assert (await client.post("/web/settings/team", data={"email": "x@y.in"})).status_code == 403
    assert (await client.post("/web/profile", data={"full_name": "Asha"})).status_code == 303

    # Disabling ends the session and blocks the next sign-in.
    asha_id = (await _users(client))[1].id
    client.cookies.clear()
    await _sign_in(client, "boss@gmail.com")
    off = await client.post(
        f"/web/settings/team/{asha_id}", data={"role": "Viewer", "active": "false"}
    )
    assert off.status_code == 303
    client.cookies.clear()
    blocked = await _sign_in(client, "asha@gmail.com")
    assert blocked.status_code == 200 and "disabled" in blocked.text


@respx.mock
async def test_forged_or_unsafe_logins_are_refused(client: httpx.AsyncClient) -> None:
    unverified = await _sign_in(client, "boss@gmail.com", verified=False)
    assert "did not confirm" in unverified.text
    assert await _users(client) == []

    # A state started in another browser (no matching cookie) is useless here.
    start = await client.get("/auth/google/login")
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    client.cookies.clear()
    stolen = await client.get("/auth/google/callback", params={"code": "c", "state": state})
    assert stolen.status_code == 200 and "expired" in stolen.text

    # Off-site redirect targets and non-Google photo URLs are dropped.
    ok = await _sign_in(
        client, "boss@gmail.com", next_url="//evil.com", picture="https://evil.com/x.png"
    )
    assert ok.headers["location"] == "/profile"
    assert (await _users(client))[0].avatar_url == ""

    # Same email from a different Google id must not take over the account.
    client.cookies.clear()
    takeover = await _sign_in(client, "boss@gmail.com", sub="someone-else")
    assert takeover.status_code == 200 and "different Google account" in takeover.text


@respx.mock
async def test_consent_is_asked_again_when_no_refresh_token(client: httpx.AsyncClient) -> None:
    again = await _sign_in(client, "boss@gmail.com", refresh_token=None)
    assert again.status_code == 303
    assert "prompt=consent" in again.headers["location"]
    assert "hg_access_token" not in client.cookies
    assert await _users(client) == []  # nothing half-saved


@respx.mock
async def test_admin_emails_in_production_and_old_admin_is_kept(client: httpx.AsyncClient) -> None:
    settings = app_of(client).state.settings
    settings.app_env = "production"
    refused = await _sign_in(client, "boss@gmail.com")
    assert "not invited" in refused.text  # a public server never crowns the first visitor

    await web_login(client, "oldadmin")  # the account from the password days
    client.cookies.clear()
    settings.admin_emails = "Boss@gmail.com, other@x.in"
    assert (await _sign_in(client, "boss@gmail.com")).status_code == 303
    users = await _users(client)
    assert [(u.username, u.email, u.role) for u in users] == [
        ("oldadmin", "boss@gmail.com", "Admin")
    ]


@respx.mock
async def test_each_person_uses_their_own_google_account(client: httpx.AsyncClient) -> None:
    await web_login(client, "asha", "Agent")
    await connect_google(client, "asha")
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "asha-token", "expires_in": 3600})
    )
    sheets = respx.post("https://sheets.googleapis.com/v4/spreadsheets").mock(
        return_value=httpx.Response(200, json={"spreadsheetId": "s1"})
    )
    made = await client.post("/web/google/sheets", data={"title": "Asha private"})
    assert made.status_code == 303
    assert sheets.calls.last.request.headers["authorization"] == "Bearer asha-token"
    files = (await client.get("/api/v1/google/files")).json()
    assert [f["name"] for f in files] == ["Asha private"]

    # Ravi neither borrows Asha's token nor sees her file.
    client.cookies.clear()
    await web_login(client, "ravi", "Agent")
    denied = await client.post("/web/google/sheets", data={"title": "Ravi"})
    assert denied.status_code == 422
    assert sheets.call_count == 1
    assert (await client.get("/api/v1/google/files")).json() == []


@respx.mock
async def test_dead_refresh_token_is_dropped(client: httpx.AsyncClient) -> None:
    await web_login(client, "asha", "Agent")
    await connect_google(client, "asha")
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    assert (await client.post("/web/google/sheets", data={"title": "x"})).status_code == 422
    assert "Not connected" in (await client.get("/profile")).text


@respx.mock
async def test_business_account_shares_the_callback_but_stays_admin_only(
    client: httpx.AsyncClient,
) -> None:
    await web_login(client, "boss")
    start = await client.get("/web/settings/google/connect")
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["redirect_uri"] == ["http://testserver/auth/google/callback"]
    params = {"code": "c", "state": query["state"][0]}
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "refresh_token": "biz"})
    )
    respx.get(USERINFO).mock(return_value=httpx.Response(200, json={"email": "office@x.in"}))

    back = await client.get("/auth/google/callback", params=params)
    finish = back.headers["location"]
    assert finish.startswith("/web/settings/google/finish?")

    client.cookies.delete("hg_access_token")
    client.cookies.delete("hg_refresh_token")
    anonymous = await client.get(finish)
    assert anonymous.headers["location"].startswith("/login")
    await web_login(client, "agent", "Agent")
    assert (await client.get(finish)).status_code == 403

    await web_login(client, "boss")
    assert (await client.get(finish)).headers["location"] == "/settings/team"
    assert "office@x.in" in (await client.get("/settings/team")).text
    assert len(await _users(client)) == 2  # connecting never signs anyone in or adds a person
