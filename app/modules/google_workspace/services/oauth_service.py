"""Google OAuth2 + PKCE service managing credentials and short-lived access tokens."""

import base64
import hashlib
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlencode

from app.core.cache import CachePort
from app.core.config import AppSettings, get_settings
from app.core.exceptions import ValidationError
from app.core.http_client import ExternalHttpClient
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.google_workspace.exceptions import (
    GoogleNotConnectedError,
    GoogleOAuthError,
)
from app.modules.google_workspace.models.google_account import (
    GoogleAccount,
    GoogleConnectionMixin,
)
from app.modules.google_workspace.repositories.google_repository import GoogleAccountRepository

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"
# Names and links of all Drive files, never their contents.
DRIVE_LIST_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"

GOOGLE_OAUTH_SCOPES: tuple[str, ...] = (
    "openid",
    CALENDAR_SCOPE,
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    DRIVE_LIST_SCOPE,
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    # Gmail: read the inbox on /google and send invoices/documents. Existing connections must
    # reconnect once to grant these.
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    # Google Chat (chat.google.com): sync spaces & send/receive messages via Google login.
    "https://www.googleapis.com/auth/chat.spaces.readonly",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.messages.create",
)


Purpose = Literal["login", "business"]


@dataclass(frozen=True, slots=True)
class GoogleLogin:
    """Result of a finished Google sign-in, before it is tied to a team member."""

    profile: dict[str, Any]
    tokens: dict[str, Any]
    next_url: str


# What each permission means to a person, for the Profile page.
GOOGLE_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    (CALENDAR_SCOPE, "Calendar & Meet", "fa-calendar-check"),
    ("https://www.googleapis.com/auth/drive.file", "Create Drive files", "fa-folder-plus"),
    (DRIVE_LIST_SCOPE, "See Drive file names", "fa-folder-open"),
    ("https://www.googleapis.com/auth/spreadsheets", "Sheets", "fa-table"),
    ("https://www.googleapis.com/auth/gmail.readonly", "Read Gmail", "fa-envelope-open"),
    ("https://www.googleapis.com/auth/gmail.send", "Send Gmail", "fa-paper-plane"),
    ("https://www.googleapis.com/auth/chat.spaces.readonly", "Google Chat Spaces", "fa-comments"),
    ("https://www.googleapis.com/auth/chat.messages.create", "Send Google Chat", "fa-comment-dots"),
)


class GoogleOAuthService:
    """OAuth2 PKCE flows and access tokens for one Google account.

    `current_user_id` says whose account to use, read at call time because FastAPI may build
    this service before the request is authenticated. None means the business account.
    """

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        repo: GoogleAccountRepository,
        cipher: CipherService,
        cache: CachePort,
        http: ExternalHttpClient,
        settings: AppSettings | None = None,
        current_user_id: Callable[[], int | None] = lambda: None,
    ) -> None:
        self._uow = uow
        self._repo = repo
        self._cipher = cipher
        self._cache = cache
        self._http = http
        self._settings = settings or get_settings()
        self._current_user_id = current_user_id

    @property
    def owner_user_id(self) -> int | None:
        """Whose account is in use (None = business account)."""
        return self._current_user_id()

    async def _account(self) -> GoogleConnectionMixin:
        uid = self.owner_user_id
        return await (self._repo.get_singleton() if uid is None else self._repo.get_for_user(uid))

    def _token_key(self) -> str:
        return f"google_oauth:access_token:{self.owner_user_id or 'business'}"

    async def _client(self) -> tuple[str, str]:
        """OAuth client id and secret: server settings first, then the saved pair."""
        if self._settings.google_client_id and self._settings.google_client_secret:
            return self._settings.google_client_id, self._settings.google_client_secret
        acct = await self._repo.get_singleton()
        if not acct.client_id or not acct.client_secret_encrypted:
            raise GoogleOAuthError(
                "Google sign-in is not set up: add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET."
            )
        secret = await self._decrypt_or_fail(acct, acct.client_secret_encrypted, "client secret")
        return acct.client_id, secret

    async def is_configured(self) -> bool:
        try:
            await self._client()
        except GoogleOAuthError:
            return False
        return True

    async def configure_credentials(
        self,
        *,
        client_id: str,
        client_secret: str,
        calendar_id: str = "primary",
        root_folder_id: str = "",
        refresh_token: str | None = None,
        email: str = "",
    ) -> GoogleAccount:
        """Store or update OAuth client credentials (and optional pre-issued refresh token)."""
        acct = await self._repo.get_singleton()
        acct.client_id = client_id.strip()
        if client_secret:
            acct.client_secret_encrypted = self._cipher.encrypt(client_secret.strip())
        acct.calendar_id = calendar_id.strip() or "primary"
        acct.root_folder_id = root_folder_id.strip()
        if email:
            acct.email = email.strip()
        if refresh_token:
            acct.refresh_token_encrypted = self._cipher.encrypt(refresh_token.strip())
            acct.connected_at = datetime.now(UTC)
            acct.scopes_json = list(GOOGLE_OAUTH_SCOPES)
            acct.last_error = ""
        await self._uow.commit()
        return acct

    async def build_auth_url(
        self,
        *,
        redirect_uri: str,
        purpose: Purpose = "business",
        next_url: str = "/",
        force_consent: bool = True,
    ) -> tuple[str, str]:
        """Return (authorization URL, state); the PKCE verifier waits in Redis for 10 minutes."""
        client_id, _ = await self._client()
        state = f"{purpose}.{secrets.token_urlsafe(24)}"
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        await self._cache.set(
            f"google_pkce:{state}",
            json.dumps(
                {
                    "verifier": verifier,
                    "redirect_uri": redirect_uri,
                    "purpose": purpose,
                    "next": next_url,
                }
            ).encode("utf-8"),
            ttl_seconds=600,
        )
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_OAUTH_SCOPES),
            "access_type": "offline",
            # Google only hands out a refresh token on the consent screen.
            "prompt": "consent" if force_consent else "select_account",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}", state

    async def _exchange_code(
        self, *, code: str, state: str, purpose: Purpose
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Spend the one-time state and swap the code for tokens; returns (tokens, flow)."""
        raw = await self._cache.get(f"google_pkce:{state}")
        if raw is None:
            raise GoogleOAuthError("Invalid or expired OAuth state.")
        await self._cache.delete(f"google_pkce:{state}")
        flow = json.loads(raw.decode("utf-8"))
        if flow.get("purpose") != purpose:
            raise GoogleOAuthError("Invalid or expired OAuth state.")

        client_id, client_secret = await self._client()
        resp = await self._http.request(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": flow["redirect_uri"],
                "grant_type": "authorization_code",
                "code_verifier": flow["verifier"],
            },
        )
        tokens = resp.json()
        if not tokens.get("access_token"):
            raise GoogleOAuthError("Google token endpoint did not return an access_token.")
        return tokens, flow

    async def _userinfo(self, access_token: str) -> dict[str, Any]:
        resp = await self._http.request(
            "GET",
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return dict(resp.json())

    async def _store_tokens(
        self, acct: GoogleConnectionMixin, tokens: dict[str, Any], *, email: str, cache_key: str
    ) -> None:
        if tokens.get("refresh_token"):
            acct.refresh_token_encrypted = self._cipher.encrypt(tokens["refresh_token"])
        acct.email = email or acct.email
        acct.connected_at = datetime.now(UTC)
        # People can untick permissions on Google's screen, so keep what was really granted.
        acct.scopes_json = str(tokens.get("scope") or " ".join(GOOGLE_OAUTH_SCOPES)).split()
        acct.last_error = ""
        ttl = max(int(tokens.get("expires_in", 3500)) - 60, 60)
        await self._cache.set(cache_key, tokens["access_token"].encode("utf-8"), ttl_seconds=ttl)

    async def handle_callback(self, *, code: str, state: str) -> GoogleAccount:
        """Finish connecting the business account."""
        tokens, _ = await self._exchange_code(code=code, state=state, purpose="business")
        acct = await self._repo.get_singleton()
        profile = await self._userinfo(tokens["access_token"])
        await self._store_tokens(
            acct,
            tokens,
            email=str(profile.get("email", "")),
            cache_key="google_oauth:access_token:business",
        )
        await self._uow.commit()
        return acct

    async def finish_login(self, *, code: str, state: str) -> GoogleLogin:
        """Exchange a sign-in code. The profile comes straight from Google over TLS."""
        tokens, flow = await self._exchange_code(code=code, state=state, purpose="login")
        profile = await self._userinfo(tokens["access_token"])
        return GoogleLogin(profile=profile, tokens=tokens, next_url=str(flow.get("next") or "/"))

    async def save_user_connection(self, user_id: int, login: GoogleLogin) -> bool:
        """Attach the sign-in's tokens to the user (no commit). False = consent screen needed."""
        acct = await self._repo.get_for_user(user_id)
        if not login.tokens.get("refresh_token") and not acct.refresh_token_encrypted:
            return False
        await self._store_tokens(
            acct,
            login.tokens,
            email=str(login.profile.get("email", "")),
            cache_key=f"google_oauth:access_token:{user_id}",
        )
        return True

    async def get_access_token(self) -> tuple[str, GoogleConnectionMixin]:
        """Return a valid cached or refreshed Google OAuth access token and account."""
        acct = await self._account()
        if not acct.refresh_token_encrypted:
            raise GoogleNotConnectedError(
                "Google is not connected. Reconnect it from your Profile page."
                if self.owner_user_id
                else "The business Google account is not connected. Connect it in Settings."
            )

        cached = await self._cache.get(self._token_key())
        if cached is not None:
            return cached.decode("utf-8"), acct

        client_id, client_secret = await self._client()
        refresh_token = await self._decrypt_or_fail(
            acct, acct.refresh_token_encrypted, "refresh token"
        )

        resp = await self._http.request(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            raise_for_status=False,  # a revoked token (400 invalid_grant) must be recorded below
        )
        token_data = resp.json() if resp.content else {}
        access_token = token_data.get("access_token", "")
        if not access_token:
            reason = token_data.get("error_description") or token_data.get("error") or ""
            acct.last_error = f"Failed to refresh Google access token. {reason}".strip()
            if self.owner_user_id and token_data.get("error") == "invalid_grant":
                acct.refresh_token_encrypted = ""  # dead token: next sign-in asks for a new one
            await self._uow.commit()
            raise GoogleOAuthError(acct.last_error)

        ttl = max(int(token_data.get("expires_in", 3500)) - 60, 60)
        await self._cache.set(self._token_key(), access_token.encode("utf-8"), ttl_seconds=ttl)
        return access_token, acct

    async def _decrypt_or_fail(
        self, acct: GoogleConnectionMixin, ciphertext: str, label: str
    ) -> str:
        try:
            return self._cipher.decrypt(ciphertext)
        except ValidationError as exc:
            acct.last_error = (
                f"Stored Google {label} could not be decrypted (encryption key changed). "
                "Please connect Google again."
            )
            await self._uow.commit()
            raise GoogleOAuthError(acct.last_error) from exc

    async def get_status(self) -> GoogleConnectionMixin:
        return await self._account()

    async def disconnect(self) -> GoogleConnectionMixin:
        acct = await self._account()
        acct.refresh_token_encrypted = ""
        acct.connected_at = None
        acct.scopes_json = []
        await self._cache.delete(self._token_key())
        await self._uow.commit()
        return acct

    async def test_connection(self) -> dict[str, Any]:
        """Verify live Google OAuth token refresh and Calendar API access."""
        acct = await self._account()
        if not await self.is_configured():
            return {
                "ok": False,
                "email": acct.email,
                "calendar_id": acct.calendar_id,
                "calendar_summary": "",
                "latency_ms": 0,
                "error": "Google Client ID and Client Secret are not configured yet.",
            }
        if not acct.refresh_token_encrypted:
            return {
                "ok": False,
                "email": acct.email,
                "calendar_id": acct.calendar_id,
                "calendar_summary": "",
                "latency_ms": 0,
                "error": "No refresh token stored. Click 'Connect with Google OAuth' first.",
            }

        t0 = time.perf_counter()
        try:
            token, acct = await self.get_access_token()
            headers = {"Authorization": f"Bearer {token}"}

            user_resp = await self._http.request(
                "GET",
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers=headers,
                request_timeout=10.0,
                raise_for_status=False,
            )
            email = acct.email
            if user_resp.status_code < 400 and user_resp.content:
                email = user_resp.json().get("email", email) or email

            cal_id = acct.calendar_id or "primary"
            cal_resp = await self._http.request(
                "GET",
                f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}",
                headers=headers,
                request_timeout=10.0,
                raise_for_status=False,
            )
            if cal_resp.status_code >= 400:
                detail = cal_resp.text[:240] if cal_resp.text else f"HTTP {cal_resp.status_code}"
                raise GoogleOAuthError(f"Calendar API check failed: {detail}")
            cal_summary = ""
            if cal_resp.content:
                cal_summary = str(cal_resp.json().get("summary", ""))

            acct.email = email
            acct.last_error = ""
            await self._uow.commit()
            elapsed = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "email": email,
                "calendar_id": cal_id,
                "calendar_summary": cal_summary,
                "latency_ms": elapsed,
                "error": "",
            }
        except Exception as exc:
            acct.last_error = str(exc)[:400]
            await self._uow.commit()
            elapsed = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": False,
                "email": acct.email,
                "calendar_id": acct.calendar_id,
                "calendar_summary": "",
                "latency_ms": elapsed,
                "error": str(exc),
            }
