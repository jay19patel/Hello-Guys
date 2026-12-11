"""Google OAuth2 + PKCE service managing credentials and short-lived access tokens."""

import base64
import hashlib
import json
import secrets
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import structlog

from app.core.cache import CachePort
from app.core.exceptions import ValidationError
from app.core.http_client import ExternalHttpClient
from app.core.security import CipherService
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.google_workspace.exceptions import (
    GoogleNotConnectedError,
    GoogleOAuthError,
)
from app.modules.google_workspace.models.google_account import GoogleAccount
from app.modules.google_workspace.repositories.google_repository import GoogleAccountRepository

GOOGLE_OAUTH_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/userinfo.email",
)


class GoogleOAuthService:
    """Manages OAuth2 PKCE setup, token exchange, refresh token rotation, and caching."""

    def __init__(
        self,
        *,
        uow: SQLAlchemyUnitOfWork,
        repo: GoogleAccountRepository,
        cipher: CipherService,
        cache: CachePort,
        http: ExternalHttpClient,
    ) -> None:
        self._uow = uow
        self._repo = repo
        self._cipher = cipher
        self._cache = cache
        self._http = http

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

    async def build_auth_url(self, *, redirect_uri: str) -> str:
        """Generate Google OAuth2 authorization URL with PKCE verifier saved in Redis."""
        acct = await self._repo.get_singleton()
        if not acct.client_id or not acct.client_secret_encrypted:
            raise GoogleOAuthError("Google client_id and client_secret must be configured first.")

        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        await self._cache.set(
            f"google_pkce:{state}",
            json.dumps({"verifier": verifier, "redirect_uri": redirect_uri}).encode("utf-8"),
            ttl_seconds=600,
        )
        params = {
            "client_id": acct.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"

    async def handle_callback(self, *, code: str, state: str) -> GoogleAccount:
        """Verify PKCE state and exchange authorization code for tokens."""
        raw = await self._cache.get(f"google_pkce:{state}")
        if raw is None:
            raise GoogleOAuthError("Invalid or expired OAuth state.")
        await self._cache.delete(f"google_pkce:{state}")

        pkce_data = json.loads(raw.decode("utf-8"))
        acct = await self._repo.get_singleton()
        client_secret = await self._decrypt_or_fail(
            acct, acct.client_secret_encrypted, "client secret"
        )

        resp = await self._http.request(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": acct.client_id,
                "client_secret": client_secret,
                "redirect_uri": pkce_data["redirect_uri"],
                "grant_type": "authorization_code",
                "code_verifier": pkce_data["verifier"],
            },
        )
        token_data = resp.json()
        access_token = token_data.get("access_token", "")
        refresh_token = token_data.get("refresh_token", "")
        if not access_token:
            raise GoogleOAuthError("Google token endpoint did not return an access_token.")

        if refresh_token:
            acct.refresh_token_encrypted = self._cipher.encrypt(refresh_token)
        acct.connected_at = datetime.now(UTC)
        acct.scopes_json = list(GOOGLE_OAUTH_SCOPES)
        acct.last_error = ""

        # Fetch connected user's email address when available.
        try:
            user_resp = await self._http.request(
                "GET",
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            acct.email = user_resp.json().get("email", acct.email)
        except Exception as exc:
            structlog.get_logger(__name__).warning("google_userinfo_fetch_skipped", error=str(exc))

        ttl = max(int(token_data.get("expires_in", 3500)) - 60, 60)
        await self._cache.set(
            "google_oauth:access_token", access_token.encode("utf-8"), ttl_seconds=ttl
        )
        await self._uow.commit()
        return acct

    async def get_access_token(self) -> tuple[str, GoogleAccount]:
        """Return a valid cached or refreshed Google OAuth access token and account."""
        acct = await self._repo.get_singleton()
        if not acct.refresh_token_encrypted:
            raise GoogleNotConnectedError(
                "Google Workspace is not connected. Connect via /api/v1/google/auth-url."
            )

        cached = await self._cache.get("google_oauth:access_token")
        if cached is not None:
            return cached.decode("utf-8"), acct

        client_secret = await self._decrypt_or_fail(
            acct, acct.client_secret_encrypted, "client secret"
        )
        refresh_token = await self._decrypt_or_fail(
            acct, acct.refresh_token_encrypted, "refresh token"
        )

        resp = await self._http.request(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": acct.client_id,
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
            await self._uow.commit()
            raise GoogleOAuthError(acct.last_error)

        ttl = max(int(token_data.get("expires_in", 3500)) - 60, 60)
        await self._cache.set(
            "google_oauth:access_token", access_token.encode("utf-8"), ttl_seconds=ttl
        )
        return access_token, acct

    async def _decrypt_or_fail(self, acct: GoogleAccount, ciphertext: str, label: str) -> str:
        try:
            return self._cipher.decrypt(ciphertext)
        except ValidationError as exc:
            acct.last_error = (
                f"Stored Google {label} could not be decrypted (encryption key changed). "
                "Please re-enter and save credentials in Settings."
            )
            await self._uow.commit()
            raise GoogleOAuthError(acct.last_error) from exc

    async def get_status(self) -> GoogleAccount:
        return await self._repo.get_singleton()

    async def disconnect(self) -> GoogleAccount:
        acct = await self._repo.get_singleton()
        acct.refresh_token_encrypted = ""
        acct.connected_at = None
        acct.scopes_json = []
        await self._cache.delete("google_oauth:access_token")
        await self._uow.commit()
        return acct

    async def test_connection(self) -> dict[str, Any]:
        """Verify live Google OAuth token refresh and Calendar API access."""
        acct = await self._repo.get_singleton()
        if not acct.client_id or not acct.client_secret_encrypted:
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
