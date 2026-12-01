"""Platform-wide audit logging helper usable by any app."""

import logging
from typing import Any

from core.models import AuditLog
from core.safety import safe_url

logger = logging.getLogger(__name__)


def _client_ip(request) -> str | None:
    xff = (request.META.get("HTTP_X_FORWARDED_FOR") or "").strip()
    if xff:
        return xff.split(",")[0].strip()[:45] or None
    return (request.META.get("REMOTE_ADDR") or "").strip()[:45] or None


def log_event(
    request_or_user: Any = None,
    *,
    app: str = "core",
    action: str,
    target_label: str,
    target_url: str = "",
    metadata: dict[str, Any] | None = None,
) -> AuditLog | None:
    """Record an audit log entry safely without breaking caller workflows."""
    actor = None
    ip_address = None
    if request_or_user is not None:
        if hasattr(request_or_user, "META") and hasattr(request_or_user, "user"):
            u = getattr(request_or_user, "user", None)
            if getattr(u, "is_authenticated", False):
                actor = u
            ip_address = _client_ip(request_or_user)
        elif getattr(request_or_user, "is_authenticated", False):
            actor = request_or_user

    try:
        return AuditLog.objects.create(
            actor=actor,
            app=(app or "core")[:40],
            action=(action or "event")[:60],
            target_label=(target_label or "-")[:200],
            target_url=safe_url(target_url)[:500],
            metadata=metadata or {},
            ip_address=ip_address,
        )
    except Exception:
        logger.exception("Failed to write AuditLog for %s/%s", app, action)
        return None
