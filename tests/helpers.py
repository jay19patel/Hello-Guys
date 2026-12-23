"""Sign-in shortcuts for tests: sign-in is Google-only, so sessions are issued directly."""

from typing import Any, cast

import httpx
from app.core.permissions import UserRole
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.auth_identity.repositories.user_repository import (
    RefreshTokenRepository,
    UserRepository,
)
from app.modules.auth_identity.services.auth_service import AuthService
from app.modules.google_workspace.models import GoogleUserAccount
from app.modules.google_workspace.services.oauth_service import GOOGLE_OAUTH_SCOPES
from fastapi import FastAPI
from sqlalchemy import select


def app_of(client: httpx.AsyncClient) -> FastAPI:
    return cast(FastAPI, cast(Any, client)._transport.app)


async def _session_tokens(client: httpx.AsyncClient, username: str, role: str) -> tuple[str, str]:
    """Tokens for `username`, creating the person on first use."""
    app = app_of(client)
    async with SQLAlchemyUnitOfWork(app.state.session_factory) as uow:
        user = (
            await uow.session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                username=username, email=f"{username}@example.com", role=UserRole(role).value
            )
            uow.session.add(user)
            await uow.session.flush()
        auth = AuthService(
            uow=uow,
            users=UserRepository(uow.session),
            tokens=RefreshTokenRepository(uow.session),
            jwt_provider=app.state.jwt_provider,
        )
        pair = await auth.start_session(user)
    return pair.access_token, pair.refresh_token


async def auth_headers(
    client: httpx.AsyncClient, username: str, role: str = "Admin"
) -> dict[str, str]:
    """API session: Bearer header only."""
    access, _ = await _session_tokens(client, username, role)
    return {"Authorization": f"Bearer {access}"}


async def web_login(
    client: httpx.AsyncClient, username: str, role: str = "Admin"
) -> dict[str, str]:
    """Browser session: cookies on the client (also returns the Bearer header)."""
    access, refresh = await _session_tokens(client, username, role)
    client.cookies.set("hg_access_token", access, domain="testserver.local", path="/")
    client.cookies.set("hg_refresh_token", refresh, domain="testserver.local", path="/")
    return {"Authorization": f"Bearer {access}"}


async def connect_google(client: httpx.AsyncClient, username: str, email: str = "") -> None:
    """Give the person a connected Google account, as signing in would."""
    app = app_of(client)
    app.state.settings.google_client_id = "test-client-id"
    app.state.settings.google_client_secret = "test-secret"
    async with app.state.session_factory() as session:
        user = (await session.execute(select(User).where(User.username == username))).scalar_one()
        await session.merge(  # a visit may already have made an empty row
            GoogleUserAccount(
                user_id=user.id,
                refresh_token_encrypted=app.state.cipher.encrypt("rt"),
                email=email or user.email,
                scopes_json=list(GOOGLE_OAUTH_SCOPES),
            )
        )
        await session.commit()
