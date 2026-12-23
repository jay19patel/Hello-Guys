"""Manual expense records and the money report (income vs expenses, by month/category/client)."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, extract, func, select, update

from app.core.exceptions import NotFoundError, ValidationError
from app.core.unit_of_work import SQLAlchemyUnitOfWork
from app.modules.auth_identity.models.user import User
from app.modules.crm.models.crm_models import (
    Customer,
    Expense,
    ExpenseBudget,
    ExpenseCategory,
    Opportunity,
    PaymentMilestone,
)
from app.shared.text_utils import slugify

# Built-in categories: key -> (label, Font Awesome icon). Yours are added from the DB.
EXPENSE_CATEGORIES: dict[str, tuple[str, str]] = {
    "hosting": ("Server & Hosting", "fa-server"),
    "ai_api": ("AI & API Usage", "fa-microchip"),
    "software": ("Software & Tools", "fa-laptop-code"),
    "domain": ("Domain & Email", "fa-globe"),
    "marketing": ("Marketing & Ads", "fa-bullhorn"),
    "team": ("Salary & Freelancers", "fa-user-group"),
    "office": ("Office & Internet", "fa-building"),
    "travel": ("Travel & Food", "fa-plane"),
    "tax": ("Tax, Bank & Fees", "fa-receipt"),
    "other": ("Other", "fa-ellipsis"),
}
RECURRING = {"": "One-time", "monthly": "Monthly", "yearly": "Yearly"}
PERIODS = {"daily": "Daily", "monthly": "Monthly"}
CUSTOM_ICON = "fa-tag"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@dataclass
class BudgetStatus:
    budget: ExpenseBudget
    spent: Decimal
    category_label: str = ""

    @property
    def pct(self) -> int:
        return int(self.spent * 100 / self.budget.amount) if self.budget.amount else 0

    @property
    def level(self) -> str:
        return "over" if self.pct >= 100 else ("near" if self.pct >= 80 else "ok")

    @property
    def label(self) -> str:
        period = PERIODS.get(self.budget.period, self.budget.period)
        return f"{period} {self.category_label or 'total spend'}"


def crossed_level(before: Decimal, after: Decimal, limit: Decimal) -> str:
    """'over' or 'near' if this expense pushed spend past 100% / 80% of the limit, else ''."""
    if before < limit <= after:
        return "over"
    near = limit * Decimal("0.8")
    return "near" if before < near <= after else ""


@dataclass
class ExpenseRow:
    expense: Expense
    customer_name: str
    deal_title: str


@dataclass
class MoneyReport:
    year: int
    income: list[Decimal]  # per month, paid payments
    expenses: list[Decimal]  # per month
    by_category: dict[str, Decimal]
    clients: list[dict[str, Any]]  # per customer: revenue, cost, margin
    client_cost: Decimal
    own_cost: Decimal
    monthly_burn: Decimal
    recurring_due: list[Expense]  # monthly bills not yet logged this month
    years: list[int]
    by_deal: list[dict[str, Any]] = field(default_factory=list)  # client cost per deal
    categories: dict[str, tuple[str, str]] = field(default_factory=lambda: EXPENSE_CATEGORIES)
    totals: dict[str, Decimal] = field(default_factory=dict)

    def chart(self) -> dict[str, Any]:
        """Data for the Chart.js canvases (plain floats for JSON)."""
        return {
            "labels": MONTHS,
            "income": [float(v) for v in self.income],
            "expenses": [float(v) for v in self.expenses],
            "profit": [float(i - e) for i, e in zip(self.income, self.expenses, strict=True)],
            "categories": [
                {"label": self.categories.get(k, (k, ""))[0], "value": float(v)}
                for k, v in sorted(self.by_category.items(), key=lambda kv: -kv[1])
            ],
        }


def recurring_status(recurring: list[Expense], today: date) -> tuple[Decimal, list[Expense]]:
    """Fixed monthly cost and the monthly bills still to log this month.

    The same bill logged every month is one subscription: keep its latest entry,
    keyed by category + vendor. A monthly bill not logged for 2 months counts as cancelled.
    """
    latest: dict[tuple[str, str], Expense] = {}
    for e in sorted(recurring, key=lambda x: (x.spent_on, x.id or 0)):
        latest[(e.category, (e.vendor or e.note).strip().lower())] = e
    burn = Decimal(0)
    due: list[Expense] = []
    month_start = today.replace(day=1)
    for e in latest.values():
        if e.recurring == "yearly" and e.spent_on > today - timedelta(days=366):
            burn += e.amount / 12
        elif e.recurring == "monthly" and e.spent_on > today - timedelta(days=62):
            burn += e.amount
            if e.spent_on < month_start:
                due.append(e)
    return burn.quantize(Decimal("1")), sorted(due, key=lambda x: -x.amount)


class ExpenseService:
    """Records expenses by hand and builds the yearly money report."""

    def __init__(
        self,
        uow: SQLAlchemyUnitOfWork,
        *,
        base_currency: str = "INR",
        timezone: str = "Asia/Kolkata",
    ) -> None:
        self._uow = uow
        self._s = uow.session
        self._currency = base_currency.upper()
        self._tz = ZoneInfo(timezone)

    async def add(
        self,
        *,
        spent_on: date,
        amount: Decimal,
        category: str,
        vendor: str = "",
        note: str = "",
        recurring: str = "",
        customer_id: int | None = None,
        opportunity_id: int | None = None,
        created_by_id: int | None = None,
    ) -> Expense:
        if amount <= 0:
            raise ValidationError("Amount must be more than 0.", code="crm.expense_amount")
        if category not in await self.categories():
            raise ValidationError("Unknown expense category.", code="crm.expense_category")
        if recurring not in RECURRING:
            raise ValidationError(
                "Repeat must be monthly, yearly or none.", code="crm.expense_repeat"
            )
        if opportunity_id:
            opp = await self._s.get(Opportunity, opportunity_id)
            if opp is None:
                raise NotFoundError(f"Deal {opportunity_id} not found.", code="crm.opp_not_found")
            customer_id = opp.customer_id  # a deal cost is always its customer's cost too
        elif customer_id and await self._s.get(Customer, customer_id) is None:
            raise NotFoundError(f"Customer {customer_id} not found.", code="crm.customer_not_found")
        exp = Expense(
            spent_on=spent_on,
            amount=amount,
            category=category,
            vendor=vendor.strip()[:120],
            note=note.strip()[:255],
            recurring=recurring,
            customer_id=customer_id or None,
            opportunity_id=opportunity_id or None,
            created_by_id=created_by_id,
        )
        self._s.add(exp)
        await self._uow.commit()
        return exp

    async def _get(self, expense_id: int) -> Expense:
        exp = await self._s.get(Expense, expense_id)
        if exp is None:
            raise NotFoundError(f"Expense {expense_id} not found.", code="crm.expense_not_found")
        return exp

    async def repeat(self, expense_id: int, *, created_by_id: int | None = None) -> Expense:
        """Log the same bill again, dated today (server rent, API bill...)."""
        src = await self._get(expense_id)
        return await self.add(
            spent_on=self.today(),
            amount=src.amount,
            category=src.category,
            vendor=src.vendor,
            note=src.note,
            recurring=src.recurring,
            customer_id=src.customer_id,
            opportunity_id=src.opportunity_id,
            created_by_id=created_by_id,
        )

    async def delete(self, expense_id: int) -> None:
        await self._s.delete(await self._get(expense_id))
        await self._uow.commit()

    def today(self) -> date:
        return datetime.now(self._tz).date()

    # --- categories ---------------------------------------------------------

    async def categories(self) -> dict[str, tuple[str, str]]:
        """Built-in categories, then yours (A-Z). 'Other' stays last."""
        mine = (
            await self._s.execute(select(ExpenseCategory).order_by(ExpenseCategory.label))
        ).scalars()
        merged = {k: v for k, v in EXPENSE_CATEGORIES.items() if k != "other"}
        merged.update({c.key: (c.label, CUSTOM_ICON) for c in mine})
        merged["other"] = EXPENSE_CATEGORIES["other"]
        return merged

    async def custom_categories(self) -> list[ExpenseCategory]:
        return list(
            (
                await self._s.execute(select(ExpenseCategory).order_by(ExpenseCategory.label))
            ).scalars()
        )

    async def add_category(self, label: str) -> ExpenseCategory:
        label = " ".join(label.split())[:60]
        existing = await self.categories()
        if not label:
            raise ValidationError("Category name is empty.", code="crm.category_blank")
        if any(v[0].lower() == label.lower() for v in existing.values()):
            raise ValidationError(f"'{label}' already exists.", code="crm.category_exists")
        base = "c_" + (slugify(label).replace("-", "_")[:18] or "cat")
        key, n = base, 2
        while key in existing:  # same slug from a different name, e.g. "IT-Assets" vs "IT Assets"
            key, n = f"{base[:20]}_{n}", n + 1
        cat = ExpenseCategory(key=key, label=label)
        self._s.add(cat)
        await self._uow.commit()
        return cat

    async def delete_category(self, category_id: int) -> int:
        """Remove your category. Its expenses move to Other; its limits are removed."""
        cat = await self._s.get(ExpenseCategory, category_id)
        if cat is None:
            raise NotFoundError(f"Category {category_id} not found.", code="crm.category_not_found")
        moved = (
            await self._s.execute(
                select(func.count()).select_from(Expense).where(Expense.category == cat.key)
            )
        ).scalar_one()
        await self._s.execute(
            update(Expense).where(Expense.category == cat.key).values(category="other")
        )
        await self._s.execute(delete(ExpenseBudget).where(ExpenseBudget.category == cat.key))
        await self._s.delete(cat)
        await self._uow.commit()
        return int(moved)

    # --- limits -------------------------------------------------------------

    async def admin_ids(self) -> list[int]:
        """Admins get limit alerts (money is an owner's call)."""
        stmt = select(User.id).where(User.is_active.is_(True), User.role == "Admin")
        return list((await self._s.execute(stmt)).scalars())

    async def add_budget(
        self, *, period: str, amount: Decimal, category: str = ""
    ) -> ExpenseBudget:
        if period not in PERIODS:
            raise ValidationError("Limit must be daily or monthly.", code="crm.budget_period")
        if amount <= 0:
            raise ValidationError("Limit must be more than 0.", code="crm.budget_amount")
        if category and category not in await self.categories():
            raise ValidationError("Unknown expense category.", code="crm.expense_category")
        budget = ExpenseBudget(period=period, amount=amount, category=category)
        self._s.add(budget)
        await self._uow.commit()
        return budget

    async def delete_budget(self, budget_id: int) -> None:
        budget = await self._s.get(ExpenseBudget, budget_id)
        if budget is None:
            raise NotFoundError(f"Limit {budget_id} not found.", code="crm.budget_not_found")
        await self._s.delete(budget)
        await self._uow.commit()

    async def _spent(self, budget: ExpenseBudget, day: date) -> Decimal:
        start = day if budget.period == "daily" else day.replace(day=1)
        end = (
            day
            if budget.period == "daily"
            else (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        )
        stmt = select(func.coalesce(func.sum(Expense.amount), 0)).where(
            Expense.spent_on >= start, Expense.spent_on <= end
        )
        if budget.category:
            stmt = stmt.where(Expense.category == budget.category)
        return Decimal((await self._s.execute(stmt)).scalar_one())

    async def budget_status(self, day: date | None = None) -> list[BudgetStatus]:
        """Each limit with what is spent so far today / this month."""
        day = day or self.today()
        budgets = (
            await self._s.execute(select(ExpenseBudget).order_by(ExpenseBudget.id))
        ).scalars()
        cats = await self.categories()
        return [
            BudgetStatus(b, await self._spent(b, day), cats.get(b.category, ("", ""))[0])
            for b in budgets
        ]

    async def crossed_budgets(self, exp: Expense) -> list[tuple[BudgetStatus, str]]:
        """Limits this new expense pushed past 80% ('near') or 100% ('over')."""
        out: list[tuple[BudgetStatus, str]] = []
        for st in await self.budget_status(exp.spent_on):
            b = st.budget
            if b.category and b.category != exp.category:
                continue
            level = crossed_level(st.spent - exp.amount, st.spent, b.amount)
            if level:
                out.append((st, level))
        return out

    @staticmethod
    def _where(
        *,
        year: int | None = None,
        month: int | None = None,
        category: str = "",
        scope: str = "",
        customer_id: int | None = None,
        opportunity_id: int | None = None,
    ) -> list[Any]:
        """SQL conditions shared by the list and its month totals."""
        conds: list[Any] = []
        if year:
            conds.append(extract("year", Expense.spent_on) == year)
        if month:
            conds.append(extract("month", Expense.spent_on) == month)
        if category:
            conds.append(Expense.category == category)
        if scope == "client":
            conds.append(Expense.customer_id.is_not(None))
        elif scope == "own":
            conds.append(Expense.customer_id.is_(None))
        if opportunity_id:
            conds.append(Expense.opportunity_id == opportunity_id)
        elif customer_id:
            conds.append(Expense.customer_id == customer_id)
        return conds

    async def list_rows(self, *, limit: int = 300, **filters: Any) -> list[ExpenseRow]:
        stmt = (
            select(Expense, Customer.name, Opportunity.title)
            .outerjoin(Customer, Customer.id == Expense.customer_id)
            .outerjoin(Opportunity, Opportunity.id == Expense.opportunity_id)
            .where(*self._where(**filters))
            .order_by(Expense.spent_on.desc(), Expense.id.desc())
            .limit(limit)
        )
        rows = (await self._s.execute(stmt)).all()
        return [ExpenseRow(e, cname or "", dtitle or "") for e, cname, dtitle in rows]

    async def month_totals(self, **filters: Any) -> dict[int, tuple[int, Decimal]]:
        """month -> (count, sum) for the same filters as list_rows, over all matching rows."""
        month = extract("month", Expense.spent_on)
        stmt = (
            select(month, func.count(), func.coalesce(func.sum(Expense.amount), 0))
            .where(*self._where(**filters))
            .group_by(month)
        )
        return {int(m): (int(n), Decimal(t)) for m, n, t in (await self._s.execute(stmt)).all()}

    async def report(self, year: int) -> MoneyReport:
        # shortcut: sums a year's rows in Python; move to SQL GROUP BY past ~50k rows a year.
        today = self.today()
        cats = await self.categories()
        expenses = list(
            (
                await self._s.execute(
                    select(Expense).where(extract("year", Expense.spent_on) == year)
                )
            ).scalars()
        )
        paid = (
            await self._s.execute(
                select(PaymentMilestone.amount, PaymentMilestone.paid_at, Opportunity.customer_id)
                .join(Opportunity, Opportunity.id == PaymentMilestone.opportunity_id)
                .where(
                    PaymentMilestone.status == "paid",
                    PaymentMilestone.paid_at.is_not(None),
                    func.upper(PaymentMilestone.currency) == self._currency,
                )
            )
        ).all()

        income = [Decimal(0)] * 12
        revenue_by_customer: dict[int, Decimal] = defaultdict(Decimal)
        for amount, paid_at, cust_id in paid:
            if paid_at is None:
                continue
            local = paid_at.astimezone(self._tz).date() if paid_at.tzinfo else paid_at.date()
            if local.year == year:
                income[local.month - 1] += amount
                revenue_by_customer[cust_id] += amount

        spent = [Decimal(0)] * 12
        by_category: dict[str, Decimal] = defaultdict(Decimal)
        cost_by_customer: dict[int, Decimal] = defaultdict(Decimal)
        cost_by_deal: dict[int, Decimal] = defaultdict(Decimal)
        client_cost = own_cost = Decimal(0)
        for e in expenses:
            spent[e.spent_on.month - 1] += e.amount
            by_category[e.category if e.category in cats else "other"] += e.amount
            if e.customer_id:
                cost_by_customer[e.customer_id] += e.amount
                if e.opportunity_id:
                    cost_by_deal[e.opportunity_id] += e.amount
                client_cost += e.amount
            else:
                own_cost += e.amount

        cust_ids = set(cost_by_customer) | set(revenue_by_customer)
        names = (
            dict(
                (
                    await self._s.execute(
                        select(Customer.id, Customer.name).where(Customer.id.in_(cust_ids))
                    )
                ).all()
            )
            if cust_ids
            else {}
        )
        top = sorted(
            cust_ids,
            key=lambda c: (
                -cost_by_customer.get(c, Decimal(0)),
                -revenue_by_customer.get(c, Decimal(0)),
            ),
        )[:12]
        clients = [
            {
                "id": cid,
                "name": names.get(cid, f"Customer #{cid}"),
                "revenue": revenue_by_customer.get(cid, Decimal(0)),
                "cost": cost_by_customer.get(cid, Decimal(0)),
                "margin": revenue_by_customer.get(cid, Decimal(0))
                - cost_by_customer.get(cid, Decimal(0)),
            }
            for cid in top
        ]

        deal_rows = (
            (
                await self._s.execute(
                    select(Opportunity.id, Opportunity.title, Opportunity.customer_id).where(
                        Opportunity.id.in_(cost_by_deal)
                    )
                )
            ).all()
            if cost_by_deal
            else []
        )
        by_deal = [
            {
                "id": oid,
                "title": title,
                "customer_id": ocid,
                "customer_name": names.get(ocid, ""),
                "cost": cost_by_deal[oid],
            }
            for oid, title, ocid in sorted(deal_rows, key=lambda r: -cost_by_deal[r[0]])
        ]

        recurring = list(
            (
                await self._s.execute(
                    select(Expense).where(
                        Expense.recurring != "", Expense.spent_on > today - timedelta(days=400)
                    )
                )
            ).scalars()
        )
        burn, due = recurring_status(recurring, today)

        first = (await self._s.execute(select(func.min(Expense.spent_on)))).scalar()
        first_year = min(first.year if first else today.year, year, today.year)
        total_income, total_spent = sum(income, Decimal(0)), sum(spent, Decimal(0))
        # Months that have passed in the chosen year: the divisor for the monthly average.
        months_elapsed = 12 if year < today.year else (today.month if year == today.year else 1)
        return MoneyReport(
            year=year,
            income=income,
            expenses=spent,
            by_category=dict(by_category),
            clients=clients,
            client_cost=client_cost,
            own_cost=own_cost,
            monthly_burn=burn,
            recurring_due=due,
            by_deal=by_deal,
            categories=cats,
            years=list(range(max(today.year, year), first_year - 1, -1)),
            totals={
                "income": total_income,
                "expenses": total_spent,
                "profit": total_income - total_spent,
                "avg_month": (total_spent / months_elapsed).quantize(Decimal("1")),
                "this_month": spent[today.month - 1] if year == today.year else Decimal(0),
                "last_month": (
                    spent[today.month - 2] if year == today.year and today.month > 1 else Decimal(0)
                ),
            },
        )
