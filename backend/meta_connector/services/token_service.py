import logging
import re
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Optional, Tuple
import requests
from django.utils import timezone
from meta_connector.models import MetaConfig, PlatformAccount

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=12)
_SECRET_QS_RE = re.compile(r'((?:access_token|input_token|client_secret|fb_exchange_token)=)[^&\s\'"]+')


def _redact_secrets(text: str) -> str:
    return _SECRET_QS_RE.sub(r'\1[REDACTED]', str(text or ''))


def _get(path: str, **params) -> Tuple[Optional[dict], str]:
    """GET a Graph API path. Returns (json, '') or (None, error_message)."""
    try:
        response = requests.get(f"{MetaConfig.get_solo().graph_base_url}/{path}", params=params, timeout=10)
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        safe_exc = _redact_secrets(str(exc))
        logger.warning("Meta Graph request to %s failed: %s", path, safe_exc)
        return None, f"Could not reach Meta: {safe_exc}"
    if 'error' in data:
        return None, _redact_secrets(data['error'].get('message', 'Unknown Meta error'))
    return data, ''


def _ts(value) -> Optional[datetime]:
    # Meta uses 0 for "never".
    return datetime.fromtimestamp(value, tz=dt_timezone.utc) if value else None


class TokenService:
    """Checks tokens with Meta's /debug_token and upgrades User tokens to permanent Page tokens."""

    @classmethod
    def inspect(cls, token: str) -> Tuple[Optional[dict], str]:
        """Meta's view of a token: {type, is_valid, expires_at, data_access_expires_at, scopes, app_id, ...}.
        An expired/revoked token can't inspect itself, so Meta answers with an error, which callers treat as invalid."""
        data, error = _get('debug_token', input_token=token, access_token=token)
        if data is None:
            return None, error
        return data.get('data', {}), ''

    @classmethod
    def prepare(cls, platform: str, instagram_id: str, raw_token: str) -> Tuple[str, Optional[dict], str, str]:
        """
        Turns whatever token the user pasted into the best one we can store.
        Returns (token_to_save, debug_info, note_for_user, error). error != '' means: don't save.
        """
        raw_token = raw_token.strip()
        info, error = cls.inspect(raw_token)
        if info is None:
            if error.startswith('Could not reach Meta'):
                return raw_token, None, "Saved, but Meta could not be reached to check the token.", ''
            return '', None, '', f"Meta rejected this token: {error}"
        if not info.get('is_valid'):
            return '', None, '', f"Meta says this token is not valid: {info.get('error', {}).get('message', 'expired or revoked')}"
        if info.get('type') != 'USER':
            return raw_token, info, '', ''  # PAGE / SYSTEM_USER: store as is

        notes = []
        token = raw_token
        app_secret = MetaConfig.get_solo().app_secret
        if app_secret and info.get('expires_at'):
            data, err = _get('oauth/access_token', grant_type='fb_exchange_token', client_id=info.get('app_id'),
                             client_secret=app_secret, fb_exchange_token=raw_token)
            if data and data.get('access_token'):
                token = data['access_token']
            else:
                notes.append(f"Could not extend the User token ({err}).")
        elif not app_secret:
            notes.append("Add the App Secret above so pasted User tokens become permanent automatically.")

        if platform in (PlatformAccount.PLATFORM_INSTAGRAM, PlatformAccount.PLATFORM_FACEBOOK):
            fields = 'name,access_token,instagram_business_account' if platform == PlatformAccount.PLATFORM_INSTAGRAM else 'id,name,access_token'
            data, err = _get('me/accounts', fields=fields, access_token=token, limit=100)
            if data is None:
                return '', None, '', f"Could not list your Pages with this User token: {err}"
            pages = data.get('data', [])
            if platform == PlatformAccount.PLATFORM_INSTAGRAM:
                page = next((p for p in pages if (p.get('instagram_business_account') or {}).get('id') == instagram_id), None)
                if not page:
                    linked = ', '.join(f"{p.get('name')} → {(p.get('instagram_business_account') or {}).get('id', 'no Instagram')}" for p in pages) or 'none'
                    return '', None, '', (f"This User token has no Page linked to Instagram ID {instagram_id}. "
                                          f"Pages it can see: {linked}. Tick the Page when generating the token.")
            else:
                page = next((p for p in pages if str(p.get('id', '')) == instagram_id), None)
                if not page:
                    linked = ', '.join(f"{p.get('name')} ({p.get('id')})" for p in pages) or 'none'
                    return '', None, '', (f"This User token cannot access Facebook Page ID {instagram_id}. "
                                          f"Pages it can see: {linked}.")
            token = page['access_token']
            notes.insert(0, f"Converted your User token into the Page token for \"{page.get('name')}\".")
        else:
            notes.append("WhatsApp needs a System User token to never expire (Business Settings → System users).")

        info, error = cls.inspect(token)
        return token, info, ' '.join(notes), ''

    @classmethod
    def apply(cls, account: PlatformAccount, info: Optional[dict], error: str = '') -> None:
        """Copies debug info (or an error) onto the account's token_* fields. Caller saves."""
        account.token_checked_at = timezone.now()  # also on network errors, so page loads don't retry every time
        if info is None:
            if not error.startswith('Could not reach Meta'):
                account.token_is_valid = False  # Meta answered: the token is dead
            account.token_error = error
            return
        account.token_type = info.get('type', '')
        account.token_is_valid = bool(info.get('is_valid'))
        account.token_expires_at = _ts(info.get('expires_at'))
        account.token_data_access_expires_at = _ts(info.get('data_access_expires_at'))
        account.token_scopes = info.get('scopes', [])
        account.token_error = '' if account.token_is_valid else info.get('error', {}).get('message', '')

    @classmethod
    def refresh(cls, account: PlatformAccount) -> None:
        """Re-checks the saved token with Meta and stores the result (non-Meta channels: see verify)."""
        from meta_connector.providers import get_provider

        token = account.get_access_token()
        if not token or get_provider(account.platform):
            return
        info, error = cls.inspect(token)
        cls.apply(account, info, error)
        account.save(update_fields=[f.name for f in PlatformAccount._meta.fields if f.name.startswith('token_')])

    @classmethod
    def verify(cls, account: PlatformAccount) -> Tuple[str, str]:
        """The "Verify connection" button: token check plus one live call with the account's own ID.
        Returns (level, message) where level is 'ok' | 'warn' | 'error'."""
        from meta_connector.providers import get_provider

        token = account.get_access_token()
        if not token:
            return 'error', "No access token saved. Add one with Edit Credentials."
        if provider := get_provider(account.platform):
            level, text = provider.verify(account)
            if not text.startswith('Could not reach'):  # a network blip says nothing about the token
                account.token_is_valid = level != 'error'
                account.token_error = text if level == 'error' else ''
            account.token_checked_at = timezone.now()
            account.save(update_fields=['token_is_valid', 'token_error', 'token_checked_at'])
            return level, text
        cls.refresh(account)
        if account.token_is_valid is False:
            return 'error', f"Meta says the token is not valid: {account.token_error or 'expired or revoked'}. Paste a new token."

        if account.platform == PlatformAccount.PLATFORM_WHATSAPP:
            if not account.phone_number_id:
                return 'error', "Phone Number ID is empty. Add it with Edit Credentials."
            data, error = _get(account.phone_number_id, fields='display_phone_number,verified_name', access_token=token)
            label = data and f"{data.get('verified_name', 'WhatsApp')} ({data.get('display_phone_number', '')})"
        elif account.platform == PlatformAccount.PLATFORM_INSTAGRAM:
            if not account.instagram_id:
                return 'error', "Instagram ID is empty. Add it with Edit Credentials."
            data, error = _get(account.instagram_id, fields='username', access_token=token)
            label = data and f"@{data.get('username', account.instagram_id)}"
        else:
            data, error = _get('me', fields='id,name', access_token=token)
            if data and account.instagram_id and str(data.get('id')) != account.instagram_id:
                data, error = None, f"the token belongs to Page {data.get('id')}, not Page ID {account.instagram_id}"
            label = data and data.get('name', 'Facebook Page')

        if data is None:
            if error.startswith('Could not reach Meta'):
                return 'error', error
            return 'error', f"Token is valid, but Meta rejected the account: {error}. Check the ID and token in Edit Credentials."
        if account.missing_scopes:
            return 'warn', f"Connected as {label}, but the token is missing: {', '.join(account.missing_scopes)}. Some features will fail."
        return 'ok', f"Connected as {label}. Token {account.token_health}."

    @classmethod
    def refresh_stale(cls) -> None:
        """Cheap to call on page loads: only re-checks tokens not checked in the last 12 hours."""
        cutoff = timezone.now() - STALE_AFTER
        for account in PlatformAccount.objects.filter(is_active=True).exclude(access_token_encrypted=''):
            if not account.token_checked_at or account.token_checked_at < cutoff:
                try:
                    cls.refresh(account)
                except Exception:  # a bad token/DB row must not 500 every dashboard page
                    logger.exception("Token refresh failed for account '%s'", account.display_name)

    @classmethod
    def mark_invalid(cls, account: PlatformAccount, message: str) -> None:
        """Called when a live API call fails with error 190, so the warning shows up right away."""
        account.token_is_valid = False
        account.token_error = message
        account.token_checked_at = timezone.now()
        account.save(update_fields=['token_is_valid', 'token_error', 'token_checked_at'])
        logger.warning("Access token for account '%s' is no longer valid: %s", account.display_name, message)

    @classmethod
    def alerts(cls):
        """Active accounts whose token needs attention."""
        return [a for a in PlatformAccount.objects.filter(is_active=True)
                if a.token_health in ('missing', 'invalid', 'expired', 'expiring') or a.missing_scopes]
