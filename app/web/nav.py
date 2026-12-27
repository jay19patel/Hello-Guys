"""The app's menu, defined once.

Sidebar, top bar, mobile menu, section tabs and Hub tiles are all drawn from MODULES. Every page
belongs to exactly one module, lives at /<module>/<page>, and each module opens on its dash.
Pages pass `active_module` / `active_nav`, which are the keys used here.
"""

from dataclasses import dataclass, replace
from typing import Any, Literal

Need = Literal["", "staff", "admin", "ai"]


@dataclass(frozen=True, slots=True)
class NavItem:
    key: str
    label: str
    icon: str
    href: str
    group: str = ""
    need: Need = ""
    badge: str = ""  # WebSession attribute holding the count


@dataclass(frozen=True, slots=True)
class NavModule:
    key: str
    label: str
    icon: str
    tile: str
    about: str
    items: tuple[NavItem, ...]
    need: Need = ""

    @property
    def href(self) -> str:
        return self.items[0].href


DASH = "fa-solid fa-gauge-high"

MODULES: tuple[NavModule, ...] = (
    NavModule(
        "core", "My Day", "fa-solid fa-sun", "slate", "Your tasks, reminders and reports.",
        (
            NavItem("today", "Dashboard", DASH, "/my-day/dash"),
            NavItem(
                "followups", "Follow-ups", "fa-regular fa-square-check", "/my-day/follow-ups",
                badge="pending_followups",
            ),
            NavItem(
                "notifications", "Notifications", "fa-regular fa-bell", "/my-day/notifications",
                badge="unread_count",
            ),
            NavItem(
                "overview", "Reports", "fa-solid fa-chart-simple", "/my-day/reports", group="Review"
            ),
            NavItem(
                "briefs", "Briefs & Plans", "fa-solid fa-file-lines", "/my-day/briefs",
                group="Review",
            ),
        ),
    ),
    NavModule(
        "crm", "Sales", "fa-solid fa-handshake", "green",
        "Customers, deals, payments and expenses.",
        (
            NavItem("crm_overview", "Dashboard", DASH, "/sales/dash"),
            NavItem("crm_customers", "Customers", "fa-solid fa-users", "/sales/customers"),
            NavItem(
                "crm_opportunities", "Deals", "fa-solid fa-bullseye", "/sales/deals"
            ),
            NavItem(
                "crm_payments", "Payments", "fa-solid fa-indian-rupee-sign", "/sales/payments",
                group="Money",
            ),
            NavItem(
                "crm_expenses", "Expenses & Profit", "fa-solid fa-wallet", "/sales/expenses",
                group="Money", need="staff",
            ),
        ),
    ),
    NavModule(
        "channels", "Chats", "fa-solid fa-comments", "teal",
        "WhatsApp, Instagram and website chats.",
        (
            NavItem("channels_overview", "Dashboard", DASH, "/chats/dash"),
            NavItem("inbox", "Inbox", "fa-solid fa-inbox", "/chats/inbox"),
            NavItem("chat_contacts", "Contacts", "fa-solid fa-address-book", "/chats/contacts"),
            NavItem(
                "website_demo", "Try Website Chat", "fa-solid fa-comment-dots",
                "/chats/website-demo", need="staff",
            ),
            NavItem(
                "channels_approvals", "AI Approvals", "fa-solid fa-user-check",
                "/chats/approvals", need="ai",
            ),
            NavItem(
                "channels_accounts", "Connected Accounts", "fa-solid fa-plug",
                "/chats/accounts", group="Channels",
            ),
            NavItem(
                "channels_webhooks", "Webhook Logs", "fa-solid fa-satellite-dish",
                "/chats/webhooks", group="Channels",
            ),
        ),
    ),
    NavModule(
        "google", "Google", "fa-brands fa-google", "indigo",
        "Meetings, Gmail, Drive and Sheets.",
        (
            NavItem("google_dash", "Dashboard", DASH, "/google/dash"),
            NavItem("meetings", "Meetings", "fa-solid fa-calendar-check", "/google/meetings"),
            NavItem("google_mail", "Mail", "fa-solid fa-envelope", "/google/mail"),
            NavItem("google_files", "Drive & Sheets", "fa-solid fa-table", "/google/files"),
        ),
    ),
    NavModule(
        "pms", "Projects", "fa-solid fa-diagram-project", "indigo",
        "Client work, tasks and deadlines.",
        (
            NavItem("pms_dash", "Dashboard", DASH, "/projects/dash"),
            # base.html lists the person's own projects below this.
        ),
    ),
    NavModule(
        "cms", "Website", "fa-solid fa-globe", "teal", "Services, blog, FAQs and brand details.",
        (
            NavItem("cms_dash", "Dashboard", DASH, "/website/dash"),
            NavItem("cms_solutions", "Solutions", "fa-solid fa-layer-group", "/website/solutions"),
            NavItem("cms_blog", "Blog Posts", "fa-solid fa-newspaper", "/website/blog"),
            NavItem("cms_faqs", "FAQs", "fa-solid fa-circle-question", "/website/faqs"),
            NavItem("cms_brand", "Brand", "fa-solid fa-palette", "/website/brand"),
        ),
    ),
    NavModule(
        "ai", "AI", "fa-solid fa-wand-magic-sparkles", "plum", "AI chat, agents and usage.",
        (
            NavItem("ai_analytics", "Dashboard", DASH, "/ai/dash"),
            NavItem("ai_meeting", "AI Chat", "fa-solid fa-comments", "/ai/chat"),
            NavItem("agents", "Agents", "fa-solid fa-robot", "/ai/agents"),
        ),
        need="ai",
    ),
    NavModule(
        "settings", "Settings", "fa-solid fa-gear", "slate", "Team, AI and system health.",
        (
            NavItem("settings_dash", "Dashboard", DASH, "/settings/dash"),
            NavItem("settings_team", "Team & Access", "fa-solid fa-user-group", "/settings/team"),
            NavItem("settings_ai", "AI & Voice", "fa-solid fa-microchip", "/settings/ai"),
            NavItem(
                "ops_jobs", "Background Jobs", "fa-solid fa-gears", "/settings/jobs", group="System"
            ),
            NavItem(
                "ops_schedulers", "Schedules", "fa-solid fa-clock", "/settings/schedules",
                group="System",
            ),
            NavItem(
                "ops_audits", "Audit Log", "fa-solid fa-shield-halved", "/settings/audit",
                group="System",
            ),
        ),
        need="admin",
    ),
)


def nav_modules(session: Any) -> list[NavModule]:
    """Modules and pages this person may open."""
    allowed = {
        "": True,
        "staff": session.is_staff,
        "admin": session.is_admin,
        "ai": session.ai_enabled,
    }
    return [
        replace(m, items=tuple(i for i in m.items if allowed[i.need]))
        for m in MODULES
        if allowed[m.need]
    ]
