"""Platform-wide role-based access control stored as Django groups:
  Viewer - read-only access across workspaces (except Admin settings).
  Agent  - Viewer + create/update records, reply to contacts, manage follow-ups, use the AI agents.
  Admin  - Full access: system settings, credentials, team/roles, deletions, Django Admin.
Superusers are always Admin. Users without a role are denied dashboard access.
The groups' model permissions (checked by the AI tools) are kept in sync by sync_role_permissions().
"""

import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import AccessMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from rest_framework.permissions import BasePermission

logger = logging.getLogger(__name__)

ADMIN, AGENT, VIEWER = "Admin", "Agent", "Viewer"
ROLES = (ADMIN, AGENT, VIEWER)
LEVEL = {VIEWER: 1, AGENT: 2, ADMIN: 3}
ROLE_HELP = {
    ADMIN: "Everything: settings, credentials, team & roles, deleting, Django Admin.",
    AGENT: "Works on customers, deals, meetings, projects, follow-ups and inbox; uses the AI agents. No delete, no settings.",
    VIEWER: "Read only across CRM, projects and inbox. No AI agents.",
}
# Apps the team works in. Credentials/config models stay Admin-only.
WORK_APPS = ("crm", "pms", "core", "cms", "meta_connector", "google_workspace")
ADMIN_ONLY_MODELS = {
    "meta_connector.metaconfig", "meta_connector.platformaccount", "meta_connector.webhooklog",
    "google_workspace.googleaccount", "core.jobrunlog", "core.auditlog", "cms.sitesettings",
    "cms.aboutprofile",
}


def get_role(user):
    if not user.is_authenticated or not user.is_active:
        return None
    if user.is_superuser:
        return ADMIN
    if not hasattr(user, "_dashboard_role"):  # one query per request
        names = set(user.groups.values_list("name", flat=True))
        # Non-superusers cannot hold the full Admin role without superuser privileges.
        user._dashboard_role = next((r for r in (AGENT, VIEWER) if r in names), None)
    return user._dashboard_role


def has_role(user, minimum: str) -> bool:
    role = get_role(user)
    return role is not None and LEVEL[role] >= LEVEL[minimum]


class RoleRequiredMixin(AccessMixin):
    """Class-based views: `role` for GET/HEAD/OPTIONS, `edit_role` for mutations."""

    role = VIEWER
    edit_role = AGENT

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        needed = self.role if request.method in ("GET", "HEAD", "OPTIONS") else self.edit_role
        if not has_role(request.user, needed):
            raise PermissionDenied(f"This needs the {needed} role.")
        return super().dispatch(request, *args, **kwargs)


class HasRole(BasePermission):
    """DRF permission: GET needs Viewer; mutating methods need Agent."""

    def has_permission(self, request, view):
        needed = VIEWER if request.method in ("GET", "HEAD", "OPTIONS") else AGENT
        return has_role(request.user, needed)


def set_role(user, role: str) -> None:
    """Assign a platform role. Admin = superuser; Agent = staff (the team: AI agents, alerts, assignments)."""
    from django.contrib.auth.models import Group

    if role not in ROLES:
        raise ValueError(f"Unknown role: {role!r}")
    user.groups.remove(*Group.objects.filter(name__in=ROLES))
    user.groups.add(Group.objects.get_or_create(name=role)[0])
    user.is_superuser = role == ADMIN
    user.is_staff = role in (ADMIN, AGENT)
    user.save(update_fields=["is_staff", "is_superuser"])
    user.__dict__.pop("_dashboard_role", None)
    user.__dict__.pop("_perm_cache", None)
    user.__dict__.pop("_group_perm_cache", None)


def sync_role_permissions(**kwargs) -> None:
    """Agent: view/add/change on WORK_APPS (no delete); Viewer: view. Runs after every migrate (idempotent)."""
    from django.contrib.auth.models import Group, Permission

    perms = Permission.objects.filter(content_type__app_label__in=WORK_APPS).select_related("content_type")
    perms = [p for p in perms if f"{p.content_type.app_label}.{p.content_type.model}" not in ADMIN_ONLY_MODELS]
    wanted = {
        AGENT: [p for p in perms if p.codename.split("_", 1)[0] in ("view", "add", "change")],
        VIEWER: [p for p in perms if p.codename.startswith("view_")],
    }
    for role, role_perms in wanted.items():
        Group.objects.get_or_create(name=role)[0].permissions.set(role_perms)
    Group.objects.get_or_create(name=ADMIN)


def team():
    """Active users who handle customer work (superusers + Admin/Agent groups)."""
    return (
        get_user_model()
        .objects.filter(is_active=True)
        .filter(Q(is_superuser=True) | Q(groups__name__in=[ADMIN, AGENT]))
        .distinct()
    )


def notify_team(title: str, body: str = "", url: str = "", once_per_url: bool = False, category: str = "meta") -> None:
    """In-app global notification for every team member (once_per_url: see notifications.notify_many)."""
    from core import notifications

    notifications.notify_many(team(), title=title, body=body, url=url, category=category, once_per_url=once_per_url)
