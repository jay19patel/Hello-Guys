"""Demo expenses for the Expenses & Profit page (last ~14 months), plus 3 spending limits.

Every demo row has the note "demo data", so it is easy to remove. It also creates 3 of your
own categories (Lunch, IT Assets, Team Outing) to show how custom categories look.

    python scripts/seed_expenses_demo.py           # add (skips if demo rows exist)
    python scripts/seed_expenses_demo.py --reset   # remove demo rows, then add again
    python scripts/seed_expenses_demo.py --clear   # remove demo rows only
"""

from __future__ import annotations

import asyncio
import random
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.database import create_session_factory, create_sqlite_engine
from app.modules.auth_identity.models.user import User  # noqa: F401 - registers the users table
from app.modules.crm.models.crm_models import Expense, ExpenseBudget, ExpenseCategory, Opportunity
from sqlalchemy import delete, select

DEMO = "demo data"
# Custom categories the demo creates: key -> label.
CUSTOM = {"c_lunch": "Lunch", "c_it_assets": "IT Assets", "c_team_outing": "Team Outing"}


def _months(today: date, count: int) -> list[date]:
    """First day of each of the last `count` months, oldest first."""
    first = today.replace(day=1)
    out = []
    for _ in range(count):
        out.append(first)
        first = (first - timedelta(days=1)).replace(day=1)
    return out[::-1]


def _rows(today: date, deals: list[Opportunity]) -> list[dict[str, object]]:
    rnd = random.Random(42)  # noqa: S311 - same demo data every run
    rows: list[dict[str, object]] = []

    def add(day: date, amount: float, category: str, vendor: str, **kw: object) -> None:
        if day <= today:
            rows.append(
                {
                    "spent_on": day,
                    "amount": Decimal(str(round(amount))),
                    "category": category,
                    "vendor": vendor,
                    "note": DEMO,
                    **kw,
                }
            )

    for i, m in enumerate(_months(today, 14)):
        # Own fixed bills.
        add(m.replace(day=3), 1450, "hosting", "Hetzner", recurring="monthly")
        add(m.replace(day=5), 1950, "ai_api", "Anthropic", recurring="monthly")
        add(m.replace(day=8), rnd.uniform(600, 2600), "ai_api", "OpenAI API")
        add(m.replace(day=10), 136, "domain", "Google Workspace", recurring="monthly")
        add(m.replace(day=12), 999, "office", "Jio Fiber", recurring="monthly")
        if i % 2 == 0:
            add(m.replace(day=18), rnd.uniform(3000, 6500), "marketing", "Meta Ads")
        if i % 3 == 1:
            add(m.replace(day=20), 15000, "team", "Freelance designer")
            add(m.replace(day=26), rnd.uniform(2500, 4500), "c_team_outing", "Team dinner")
        if m.month == 4:
            add(m.replace(day=2), 899, "domain", "GoDaddy", recurring="yearly")
        # Lunch about three weekdays a week.
        day = m
        while day.month == m.month:
            if day.weekday() < 5 and rnd.random() < 0.6:
                add(day, rnd.choice([120, 180, 220, 260, 340, 450]), "c_lunch", "Lunch")
            day += timedelta(days=1)

    months = _months(today, 14)
    add(months[2].replace(day=15), 72000, "c_it_assets", "Laptop (MacBook Air)")
    add(months[9].replace(day=6), 14500, "c_it_assets", "Monitor 27in")
    add(months[11].replace(day=9), 2400, "software", "Figma (yearly seat)")

    # Client costs: their server and domain, linked to your deals.
    for n, opp in enumerate(deals[:3]):
        for m in months[-(6 - n * 2) :]:
            add(
                m.replace(day=4),
                800 + n * 300,
                "hosting",
                "DigitalOcean (client server)",
                recurring="monthly",
                customer_id=opp.customer_id,
                opportunity_id=opp.id,
            )
        add(
            months[-3].replace(day=11),
            1200,
            "domain",
            "Client domain renewal",
            customer_id=opp.customer_id,
            opportunity_id=opp.id,
        )
    return rows


async def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    settings = get_settings()
    settings.ensure_sqlite_parent_dir()
    engine = create_sqlite_engine(
        settings.database_url, busy_timeout_ms=settings.sqlite_busy_timeout_ms
    )
    try:
        await _seed(engine, mode, settings.timezone)
    finally:
        await engine.dispose()


async def _seed(engine: object, mode: str, tz: str) -> None:
    async with create_session_factory(engine)() as s:  # type: ignore[arg-type]
        demo_filter = Expense.note == DEMO
        if mode in ("--reset", "--clear"):
            gone = await s.execute(delete(Expense).where(demo_filter))
            await s.commit()
            print(f"Removed {gone.rowcount} demo expenses.")
            if mode == "--clear":
                return
        if (await s.execute(select(Expense.id).where(demo_filter).limit(1))).first():
            print("Demo expenses already exist. Use --reset to add them again.")
            return
        today = datetime.now(ZoneInfo(tz)).date()
        deals = list((await s.execute(select(Opportunity).order_by(Opportunity.id))).scalars())
        have = set((await s.execute(select(ExpenseCategory.key))).scalars())
        s.add_all(ExpenseCategory(key=k, label=v) for k, v in CUSTOM.items() if k not in have)
        rows = _rows(today, deals)
        s.add_all(Expense(**r) for r in rows)
        if not (await s.execute(select(ExpenseBudget.id).limit(1))).first():
            s.add_all(
                [
                    ExpenseBudget(period="monthly", amount=Decimal(60000)),
                    ExpenseBudget(period="daily", amount=Decimal(400), category="c_lunch"),
                    ExpenseBudget(period="monthly", amount=Decimal(6000), category="ai_api"),
                ]
            )
        await s.commit()
        print(f"Added {len(rows)} demo expenses ({min(len(deals), 3)} deals got client costs).")


if __name__ == "__main__":
    asyncio.run(main())
