"""Template filters for safe external URL rendering."""

from django import template

from core.safety import safe_url as _safe_url

register = template.Library()


@register.filter(name="safe_url")
def safe_url_filter(value) -> str:
    """Return `value` only if it is a safe relative path or http(s) URL, else ''."""
    return _safe_url(value)
