"""Google Chat REST v1 integration using the connected Google OAuth account."""

from typing import Any

from app.core.http_client import ExternalHttpClient
from app.modules.google_workspace.services.oauth_service import GoogleOAuthService

CHAT_SPACES_READ_SCOPE = "https://www.googleapis.com/auth/chat.spaces.readonly"
CHAT_MESSAGES_READ_SCOPE = "https://www.googleapis.com/auth/chat.messages.readonly"
CHAT_MESSAGES_CREATE_SCOPE = "https://www.googleapis.com/auth/chat.messages.create"


class GoogleChatService:
    """Async Google Chat v1 client backed by GoogleOAuthService."""

    _BASE = "https://chat.googleapis.com/v1"

    def __init__(self, *, oauth: GoogleOAuthService, http: ExternalHttpClient) -> None:
        self._oauth = oauth
        self._http = http

    async def has_scope(self, scope: str) -> bool:
        """Return True if the connected Google account has the requested Chat scope."""
        acct = await self._oauth.get_status()
        return bool(acct.refresh_token_encrypted) and scope in (acct.scopes_json or [])

    async def list_spaces(self, *, page_size: int = 20) -> list[dict[str, Any]]:
        """List Google Chat spaces (DMs and rooms) visible to the connected Google user."""
        token, _ = await self._oauth.get_access_token()
        resp = await self._http.request(
            "GET",
            f"{self._BASE}/spaces",
            headers={"Authorization": f"Bearer {token}"},
            params={"pageSize": max(1, min(page_size, 100))},
        )
        return list(resp.json().get("spaces", []))

    async def list_messages(self, space_name: str, *, page_size: int = 25) -> list[dict[str, Any]]:
        """List recent messages inside a Google Chat space (e.g. 'spaces/AAAA')."""
        token, _ = await self._oauth.get_access_token()
        clean_space = space_name.strip().lstrip("/")
        if not clean_space.startswith("spaces/"):
            clean_space = f"spaces/{clean_space}"
        resp = await self._http.request(
            "GET",
            f"{self._BASE}/{clean_space}/messages",
            headers={"Authorization": f"Bearer {token}"},
            params={"pageSize": max(1, min(page_size, 100))},
        )
        return list(resp.json().get("messages", []))

    async def send_message(self, *, space_name: str, text: str) -> str:
        """Post a text message to a Google Chat space and return the created message name."""
        token, _ = await self._oauth.get_access_token()
        clean_space = space_name.strip().lstrip("/")
        if not clean_space.startswith("spaces/"):
            clean_space = f"spaces/{clean_space}"
        resp = await self._http.request(
            "POST",
            f"{self._BASE}/{clean_space}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={"text": text},
        )
        return str(resp.json().get("name", ""))
