"""Shared helpers for AI tools: who the AI acts for, and id-or-name lookups.

People talk in names ("Acme's deal", "give it to Rahul"), so tools accept an id or a name.
An ambiguous name fails with the candidates, so the agent asks instead of guessing.
"""

from collections.abc import Callable, Sequence
from datetime import date
from typing import Any, TypeVar

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import AuthenticatedPrincipal, UserRole
from app.modules.auth_identity.models.user import User
from app.modules.crm.models.crm_models import Customer, Opportunity
from app.modules.hello_guy_ai.engine.tool_protocol import ToolContext

T = TypeVar("T")
_ME = {"me", "myself", "mine", "i", "mujhe", "main", "mera", "mere"}


async def acting_user(
    session: AsyncSession, ctx: ToolContext, *, write: bool = False
) -> AuthenticatedPrincipal:
    """The signed-in person the AI works for, with their own role (never elevated)."""
    user = await session.get(User, ctx.user_id) if ctx.user_id else None
    if user is None or not user.is_active or user.is_system_bot:
        raise ValueError("Only a signed-in team member can do this.")
    role = UserRole(user.role)
    if write and role not in (UserRole.ADMIN, UserRole.AGENT):
        raise ValueError("Your role is view-only; ask an Admin or Agent to make this change.")
    return AuthenticatedPrincipal(user_id=user.id, username=user.username, role=role)


def pick(
    rows: Sequence[T],
    ref: str,
    label: str,
    name_of: Callable[[T], str],
    show: Callable[[T], str] | None = None,
) -> T:
    """One match wins; an exact name beats partial ones; otherwise list the options."""
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise ValueError(f"No {label} matches '{ref}'.")
    exact = [r for r in rows if name_of(r).strip().lower() == ref.strip().lower()]
    if len(exact) == 1:
        return exact[0]
    options = "; ".join(f"id {r.id}: {(show or name_of)(r)}" for r in rows[:8])  # type: ignore[attr-defined]
    raise ValueError(f"Several {label}s match '{ref}' ({options}). Ask which one and pass its id.")


def ref_text(value: Any, label: str) -> str:
    raw = str(value if value is not None else "").strip()
    if not raw:
        raise ValueError(f"Say which {label} (id or name).")
    return raw


def parse_date(value: Any) -> date | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        raise ValueError(f"Invalid date '{raw}'. Use YYYY-MM-DD.") from None


def choice(value: Any, allowed: Sequence[str], label: str) -> str:
    clean = str(value).strip().lower().replace(" ", "_")
    if clean not in allowed:
        raise ValueError(f"Invalid {label} '{value}'. Use one of: {', '.join(allowed)}.")
    return clean


async def find_customer(session: AsyncSession, ref: Any) -> Customer:
    raw = ref_text(ref, "customer")
    if raw.isdigit() and (found := await session.get(Customer, int(raw))) is not None:
        return found
    pattern = f"%{raw}%"
    rows = (
        (
            await session.execute(
                select(Customer)
                .where(
                    or_(
                        Customer.name.ilike(pattern),
                        Customer.company.ilike(pattern),
                        Customer.email.ilike(pattern),
                        Customer.phone.ilike(pattern),
                    )
                )
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    return pick(rows, raw, "customer", lambda c: c.name, lambda c: f"{c.name} {c.company}".strip())


async def find_deal(session: AsyncSession, ref: Any) -> Opportunity:
    """By id, reference, deal title, or the customer's name."""
    raw = ref_text(ref, "deal")
    if raw.isdigit() and (found := await session.get(Opportunity, int(raw))) is not None:
        return found
    pattern = f"%{raw}%"
    rows = (
        (
            await session.execute(
                select(Opportunity)
                .where(
                    or_(
                        Opportunity.reference == raw,
                        Opportunity.title.ilike(pattern),
                        Opportunity.customer_id.in_(
                            select(Customer.id).where(Customer.name.ilike(pattern))
                        ),
                    )
                )
                .order_by(Opportunity.updated_at.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    open_rows = [o for o in rows if o.status not in ("won", "lost")]
    # "Acme's deal" means the open one when there is exactly one.
    if len(rows) > 1 and len(open_rows) == 1:
        return open_rows[0]
    return pick(rows, raw, "deal", lambda o: o.title, lambda o: f"{o.title} ({o.status})")


async def find_user(session: AsyncSession, ref: Any, ctx: ToolContext) -> User:
    """A team member by id, name, username or email; "me" is the person asking."""
    raw = ref_text(ref, "team member")
    if raw.lower() in _ME and ctx.user_id:
        raw = str(ctx.user_id)
    active = select(User).where(User.is_active.is_(True), User.is_system_bot.is_(False))
    if raw.isdigit():
        found = (await session.execute(active.where(User.id == int(raw)))).scalar_one_or_none()
        if found is not None:
            return found
    pattern = f"%{raw}%"
    rows = (
        (
            await session.execute(
                active.where(
                    or_(
                        User.full_name.ilike(pattern),
                        User.username.ilike(pattern),
                        User.email.ilike(pattern),
                    )
                ).limit(10)
            )
        )
        .scalars()
        .all()
    )
    return pick(rows, raw, "team member", lambda u: u.full_name or u.username)
