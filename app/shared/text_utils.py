"""Pure string, IP, phone, and slug utility helpers."""

import hashlib
import hmac
import re
from collections.abc import Mapping

from slugify import slugify as _lib_slugify


def slugify(text: str) -> str:
    """Create a URL-safe lowercase slug using python-slugify."""
    return _lib_slugify(text)


def normalize_phone(phone: str) -> str:
    """Strip non-digits while keeping leading '+' if present."""
    stripped = phone.strip()
    prefix = "+" if stripped.startswith("+") else ""
    digits = re.sub(r"\D", "", stripped)
    return f"{prefix}{digits}" if digits else ""


def salted_ip_hash(client_ip: str, *, salt: str) -> str:
    """Compute irreversible HMAC-SHA256 hash of a visitor IP for engagement privacy."""
    return hmac.new(salt.encode("utf-8"), client_ip.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_client_ip(
    headers: Mapping[str, str], fallback_host: str, trusted_proxies: int = 1
) -> str:
    """Client IP from X-Forwarded-For, counting only the right-most hop our own proxy appended.

    The left-most entries are client-supplied and spoofable, so they are never trusted.
    shortcut: assumes one trusted reverse proxy (nginx/ingress) appends the real IP.
    Next.js only sets the header when absent, so without such a proxy (or with the
    backend port exposed) it is spoofable.
    """
    forwarded = headers.get("x-forwarded-for") or ""
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    if trusted_proxies and len(hops) >= trusted_proxies:
        return hops[-trusted_proxies]
    return fallback_host or "unknown"
