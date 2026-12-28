"""Live Meta Graph & Telegram token verification and Instagram profile/media client."""

import re
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import structlog
from pydantic import BaseModel, Field

from app.core.http_client import ExternalHttpClient
from app.modules.channels.models.channel_models import ChannelAccount
from app.shared.mixins import utc_now

_log = structlog.get_logger(__name__)
_SECRET_QS_RE = re.compile(
    r"((?:access_token|input_token|client_secret|fb_exchange_token)=)[^&\s'\"]+"
)
_GRAPH_BASE = "https://graph.facebook.com"
_TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


def redact_secrets(text: str) -> str:
    """Strip sensitive query-string secrets from external error messages."""
    # SECURITY: Prevent access tokens or app secrets from leaking into logs or UI alerts.
    return _SECRET_QS_RE.sub(r"\1[REDACTED]", str(text or ""))


def _parse_meta_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        return None


class TokenVerifyResult(BaseModel):
    """Structured live verification outcome shown in UI and REST responses."""

    level: Literal["ok", "warn", "error"]
    message: str


class InstagramProfileData(BaseModel):
    """Validated Instagram Business profile snapshot from Graph API."""

    username: str = ""
    name: str = ""
    profile_picture_url: str = ""
    followers_count: int = 0
    follows_count: int = 0
    media_count: int = 0
    biography: str = ""


class InstagramMediaItem(BaseModel):
    """Validated Instagram Reel, Carousel, Video, or Image post item."""

    id: str
    caption: str = ""
    media_type: str = ""
    media_product_type: str = ""
    media_url: str = ""
    thumbnail_url: str = ""
    thumb: str = ""
    permalink: str = ""
    timestamp: str = ""
    like_count: int = 0
    comments_count: int = 0


class InstagramMediaPage(BaseModel):
    """Paginated Instagram media listing with cursor support."""

    items: list[InstagramMediaItem] = Field(default_factory=list)
    next_cursor: str = ""
    prev_cursor: str = ""


class MetaChannelInspector:
    """Performs live token checks and Instagram Graph reads via ExternalHttpClient."""

    def __init__(self, *, http: ExternalHttpClient) -> None:
        self._http = http

    async def _graph_get(
        self,
        graph_version: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        access_token: str = "",
    ) -> tuple[dict[str, Any] | None, str, int | None]:
        """Execute GET against Meta Graph API and normalize network/API errors."""
        url = f"{_GRAPH_BASE}/{graph_version}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {access_token}"} if access_token else None
        try:
            resp = await self._http.request(
                "GET",
                url,
                params=params,
                headers=headers,
                request_timeout=10.0,
                raise_for_status=False,
            )
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            safe_err = redact_secrets(str(exc))
            _log.warning("meta_graph_get_failed", path=path, error=safe_err)
            return None, f"Could not reach Meta: {safe_err}", None

        if not isinstance(data, dict):
            return None, f"Meta returned an unexpected response (HTTP {resp.status_code}).", None

        err_obj = data.get("error")
        if isinstance(err_obj, dict):
            code = err_obj.get("code")
            msg = redact_secrets(str(err_obj.get("message") or f"Meta HTTP {resp.status_code}"))
            return data, msg, int(code) if isinstance(code, int) else None

        if resp.is_error:
            return None, f"Meta HTTP {resp.status_code}", None
        return data, "", None

    async def _telegram_call(
        self, bot_token: str, method: str
    ) -> tuple[dict[str, Any] | None, str]:
        """Call a read-only Telegram Bot API method without exposing the token URL."""
        url = _TELEGRAM_API.format(token=bot_token, method=method)
        try:
            resp = await self._http.request(
                "POST",
                url,
                request_timeout=10.0,
                raise_for_status=False,
            )
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            # SECURITY: Telegram bot URL contains the secret token; log exception class only.
            _log.warning("telegram_call_failed", method=method, error_type=type(exc).__name__)
            return None, f"Could not reach Telegram ({type(exc).__name__})."

        if not isinstance(data, dict) or not data.get("ok"):
            desc = (data.get("description") if isinstance(data, dict) else None) or "Telegram error"
            return None, str(desc)
        result = data.get("result")
        return (result if isinstance(result, dict) else {}), ""

    def _apply_debug_info(
        self,
        account: ChannelAccount,
        info: dict[str, Any] | None,
        error: str = "",
        *,
        error_code: int | None = None,
    ) -> None:
        """Store Meta /debug_token fields onto the ChannelAccount entity."""
        account.token_checked_at = utc_now()
        if info is None:
            if error_code == 100:
                # Meta /debug_token rejects self-inspection for Page / IG tokens without App Token.
                account.token_error = ""
                return
            if not error.startswith("Could not reach Meta"):
                account.token_is_valid = False
            account.token_error = error
            return

        account.token_type = str(info.get("type") or "")
        account.token_is_valid = bool(info.get("is_valid"))
        account.token_expires_at = _parse_meta_ts(info.get("expires_at"))
        account.token_data_access_expires_at = _parse_meta_ts(info.get("data_access_expires_at"))
        scopes = info.get("scopes") or []
        account.token_scopes_json = [str(s) for s in scopes] if isinstance(scopes, list) else []
        if account.token_is_valid:
            account.token_error = ""
            return
        raw_err = info.get("error")
        err_detail: dict[str, Any] = raw_err if isinstance(raw_err, dict) else {}
        account.token_error = redact_secrets(
            str(err_detail.get("message") or error or "Expired or revoked token")
        )

    async def refresh_meta_token(
        self, account: ChannelAccount, access_token: str, graph_version: str
    ) -> bool:
        """Inspect a Meta token via /debug_token; returns True when /debug_token succeeded."""
        if not access_token or account.platform == "telegram":
            return False
        data, err, code = await self._graph_get(
            graph_version,
            "debug_token",
            params={"input_token": access_token, "access_token": access_token},
        )
        debug_data = data.get("data") if (data is not None and not err) else None
        self._apply_debug_info(
            account,
            debug_data if isinstance(debug_data, dict) else None,
            err,
            error_code=code,
        )
        return isinstance(debug_data, dict)

    async def _verify_telegram(
        self, account: ChannelAccount, bot_token: str
    ) -> TokenVerifyResult:
        """Verify Telegram bot token and webhook registration state."""
        me, err = await self._telegram_call(bot_token, "getMe")
        if me is None:
            account.token_checked_at = utc_now()
            if not err.startswith("Could not reach"):
                account.token_is_valid = False
                account.token_error = err
                return TokenVerifyResult(
                    level="error",
                    message=(
                        f"Telegram rejected the bot token: {err}. "
                        "Copy it again from @BotFather."
                    ),
                )
            account.token_error = err
            return TokenVerifyResult(level="error", message=err)

        who = f"@{me.get('username', 'bot')}"
        hook, hook_err = await self._telegram_call(bot_token, "getWebhookInfo")
        account.token_checked_at = utc_now()
        account.token_is_valid = True
        account.token_error = ""
        if hook is None or not hook.get("url"):
            msg = (
                f"Connected as {who}, but no webhook is set"
                + (f" ({hook_err})" if hook_err else "")
                + ", so inbound messages will not arrive."
            )
            return TokenVerifyResult(level="warn", message=msg)
        if hook.get("last_error_message"):
            return TokenVerifyResult(
                level="warn",
                message=(
                    f"Connected as {who}. "
                    f"Telegram last delivery error: {hook['last_error_message']}."
                ),
            )
        return TokenVerifyResult(
            level="ok",
            message=f"Connected as {who}. Webhook active and receiving updates.",
        )

    async def _verify_meta_identity(
        self, account: ChannelAccount, access_token: str, graph_version: str
    ) -> tuple[str | None, str]:
        """Call Meta Graph API with the account's own ID to confirm permissions match."""
        ext_id = account.external_account_id.strip()
        if account.platform == "whatsapp":
            if not ext_id:
                return None, "Phone Number ID is empty. Add it in Edit Credentials."
            data, err, _ = await self._graph_get(
                graph_version,
                ext_id,
                params={"fields": "display_phone_number,verified_name"},
                access_token=access_token,
            )
            if err or data is None:
                return None, err
            vname = data.get("verified_name", "WhatsApp")
            dphone = data.get("display_phone_number", "")
            label = f"{vname} ({dphone})".strip()
            return label, ""

        if account.platform == "instagram":
            if not ext_id:
                return None, "Instagram Account ID is empty. Add it in Edit Credentials."
            data, err, _ = await self._graph_get(
                graph_version,
                ext_id,
                params={"fields": "username"},
                access_token=access_token,
            )
            if err or data is None:
                return None, err
            return f"@{data.get('username', ext_id)}", ""

        data, err, _ = await self._graph_get(
            graph_version,
            "me",
            params={"fields": "id,name"},
            access_token=access_token,
        )
        if err or data is None:
            return None, err
        if ext_id and str(data.get("id", "")) != ext_id:
            return None, f"Token belongs to Page {data.get('id')}, not Page ID {ext_id}"
        return str(data.get("name") or "Facebook Page"), ""

    async def verify_connection(
        self, account: ChannelAccount, access_token: str, graph_version: str
    ) -> TokenVerifyResult:
        """Run live verification against Meta Graph, Telegram, Email, or Google Meet."""
        token = access_token.strip()
        if account.platform == "email":
            account.token_checked_at = utc_now()
            if "@" in account.external_account_id:
                account.token_is_valid = True
                account.token_error = ""
                return TokenVerifyResult(
                    level="ok",
                    message=(
                        f"Email channel ready for {account.external_account_id}. "
                        "Outbound replies use your connected Google (Gmail) account."
                    ),
                )
            msg = "External account ID must be a valid email address."
            account.token_is_valid = False
            account.token_error = msg
            return TokenVerifyResult(level="error", message=msg)

        if account.platform == "google_chat":
            account.token_checked_at = utc_now()
            if account.external_account_id.strip():
                account.token_is_valid = True
                account.token_error = ""
                return TokenVerifyResult(
                    level="ok",
                    message=(
                        f"Google Chat channel active for '{account.external_account_id}'."
                    ),
                )
            account.token_is_valid = False
            account.token_error = "Google email or Space ID is required."  # noqa: S105
            return TokenVerifyResult(level="error", message=account.token_error)

        if not token:
            return TokenVerifyResult(
                level="error",
                message="No access token saved. Add one using Edit Credentials.",
            )
        if account.platform == "telegram":
            return await self._verify_telegram(account, token)

        inspected = await self.refresh_meta_token(account, token, graph_version)
        if account.token_is_valid is False:
            reason = account.token_error or "expired or revoked"
            return TokenVerifyResult(
                level="error",
                message=f"Meta says the token is not valid: {reason}. Paste a new token.",
            )

        label, id_err = await self._verify_meta_identity(account, token, graph_version)
        if label is None:
            if id_err.startswith("Could not reach Meta"):
                return TokenVerifyResult(level="error", message=id_err)
            account.token_is_valid = False
            account.token_error = id_err
            account.token_checked_at = utc_now()
            return TokenVerifyResult(
                level="error",
                message=(
                    f"Meta rejected the account check: {id_err}. "
                    "Check the External ID and token in Edit Credentials."
                ),
            )

        account.token_is_valid = True
        account.token_error = ""
        account.token_checked_at = utc_now()
        missing = account.missing_scopes if inspected else []
        if missing:
            return TokenVerifyResult(
                level="warn",
                message=f"Connected as {label}, but missing scopes: {', '.join(missing)}.",
            )
        if not inspected:
            return TokenVerifyResult(
                level="ok",
                message=(
                    f"Connected as {label}. Live Graph API check passed "
                    "(scope/expiry metadata unavailable for Page/IG token)."
                ),
            )
        return TokenVerifyResult(
            level="ok",
            message=f"Connected as {label}. Token {account.token_health}.",
        )

    async def fetch_instagram_profile(
        self, account: ChannelAccount, access_token: str, graph_version: str
    ) -> tuple[InstagramProfileData | None, str]:
        """Fetch live Instagram Business profile metadata."""
        if not access_token:
            return None, "No access token saved for this account. Add one in Edit Credentials."
        if not account.external_account_id:
            return None, "Instagram Account ID is empty. Add it in Edit Credentials."
        data, err, code = await self._graph_get(
            graph_version,
            account.external_account_id,
            params={
                "fields": (
                    "username,name,profile_picture_url,followers_count,"
                    "follows_count,media_count,biography"
                )
            },
            access_token=access_token,
        )
        if err or data is None:
            if code == 190:
                account.token_is_valid = False
                account.token_error = err
                account.token_checked_at = utc_now()
            return None, err
        return InstagramProfileData.model_validate(data), ""

    async def fetch_instagram_media(
        self,
        account: ChannelAccount,
        access_token: str,
        graph_version: str,
        *,
        after: str = "",
        before: str = "",
        limit: int = 9,
    ) -> tuple[InstagramMediaPage, str]:
        """Fetch paginated Reels & Posts from the Instagram Business account."""
        if not access_token:
            return InstagramMediaPage(), "No access token saved for this account."
        if not account.external_account_id:
            return InstagramMediaPage(), "Instagram Account ID is empty."
        safe_limit = limit if limit in (6, 9, 12, 24) else 9
        params: dict[str, Any] = {
            "fields": (
                "id,caption,media_type,media_product_type,media_url,thumbnail_url,"
                "permalink,timestamp,like_count,comments_count"
            ),
            "limit": safe_limit,
        }
        if after:
            params["after"] = after
        elif before:
            params["before"] = before

        data, err, code = await self._graph_get(
            graph_version,
            f"{account.external_account_id}/media",
            params=params,
            access_token=access_token,
        )
        if err or data is None:
            if code == 190:
                account.token_is_valid = False
                account.token_error = err
                account.token_checked_at = utc_now()
            return InstagramMediaPage(), err

        raw_items = data.get("data") or []
        items: list[InstagramMediaItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            media_type = str(raw.get("media_type") or "")
            thumb = str(
                raw.get("thumbnail_url")
                or (raw.get("media_url") if media_type != "VIDEO" else "")
                or ""
            )
            items.append(
                InstagramMediaItem(
                    id=str(raw["id"]),
                    caption=str(raw.get("caption") or ""),
                    media_type=media_type,
                    media_product_type=str(raw.get("media_product_type") or ""),
                    media_url=str(raw.get("media_url") or ""),
                    thumbnail_url=str(raw.get("thumbnail_url") or ""),
                    thumb=thumb,
                    permalink=str(raw.get("permalink") or ""),
                    timestamp=str(raw.get("timestamp") or ""),
                    like_count=int(raw.get("like_count") or 0),
                    comments_count=int(raw.get("comments_count") or 0),
                )
            )

        raw_paging = data.get("paging")
        paging: dict[str, Any] = raw_paging if isinstance(raw_paging, dict) else {}
        raw_cursors = paging.get("cursors")
        cursors: dict[str, Any] = raw_cursors if isinstance(raw_cursors, dict) else {}
        next_cursor = str(cursors.get("after") or "") if paging.get("next") else ""
        prev_cursor = (
            str(cursors.get("before") or "") if paging.get("previous") and (after or before) else ""
        )
        return InstagramMediaPage(
            items=items, next_cursor=next_cursor, prev_cursor=prev_cursor
        ), ""

    async def post_instagram_public_reply(
        self,
        *,
        access_token: str,
        graph_version: str,
        comment_id: str,
        message: str,
    ) -> tuple[bool, str]:
        """Post an optional public comment reply beneath an Instagram comment."""
        if not access_token or not comment_id or not message.strip():
            return False, ""
        url = f"{_GRAPH_BASE}/{graph_version}/{comment_id}/replies"
        try:
            resp = await self._http.request(
                "POST",
                url,
                headers={"Authorization": f"Bearer {access_token}"},
                data={"message": message.strip()},
                request_timeout=10.0,
                raise_for_status=False,
            )
            if 200 <= resp.status_code < 300:
                return True, ""
            return False, f"Public reply HTTP {resp.status_code}"
        except httpx.HTTPError as exc:
            _log.warning(
                "instagram_public_reply_failed",
                comment_id=comment_id,
                error=type(exc).__name__,
            )
            return False, "Could not reach Meta for public reply."
