"""SSR routes for manual expenses and the money report (income vs expenses)."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response

from app.core.exceptions import ValidationError
from app.modules.crm.dependencies import (
    CustomerServiceDep,
    ExpenseServiceDep,
    OpportunityServiceDep,
)
from app.modules.crm.models.crm_models import Expense
from app.modules.crm.services.expense_service import (
    MONTHS,
    PERIODS,
    RECURRING,
    ExpenseService,
)
from app.modules.workspace_ops.dependencies import NotificationServiceDep
from app.modules.workspace_ops.services.notification_service import NotificationService
from app.shared.constants import MAX_PAGE_SIZE
from app.shared.schemas import PageParams
from app.web.deps import WebAdminDep, WebStaffDep, _fmt_currency, redirect_see_other, render_page
from app.web.routes_agency import _form_number, _parse_opt_date

router = APIRouter()


def _opt_int(raw: str) -> int | None:
    return int(raw) if raw.strip().isdigit() else None


async def _alert_limits(
    exp: Expense, expenses: ExpenseService, notifications: NotificationService, user_id: int
) -> None:
    """Notify admins and whoever added it when this expense nears (80%) or crosses a limit."""
    for st, level in await expenses.crossed_budgets(exp):
        word = "crossed" if level == "over" else "reached 80% of"
        await notifications.notify(
            user_ids=[user_id, *await expenses.admin_ids()],
            title=f"Spending {word} your {st.label.lower()} limit",
            body=f"{_fmt_currency(st.spent)} of {_fmt_currency(st.budget.amount)} spent"
            f" ({st.pct}%). Last: {_fmt_currency(exp.amount)} {exp.vendor}".strip(),
            url=f"/sales/expenses?year={exp.spent_on.year}",
            category="expenses",
            level="error" if level == "over" else "warning",
        )


@router.get("/sales/expenses")
async def expenses_page(
    request: Request,
    session: WebStaffDep,
    expenses: ExpenseServiceDep,
    customers: CustomerServiceDep,
    opps: OpportunityServiceDep,
    year: int = 0,
    month: int = 0,
    category: str = "",
    scope: str = "",
    customer_id: int = 0,
    deal_id: int = 0,
    show: int = 25,
) -> Response:
    categories = await expenses.categories()
    today = expenses.today()
    year = year if 2000 <= year <= today.year + 1 else today.year
    month = month if 1 <= month <= 12 else 0
    category = category if category in categories else ""
    scope = scope if scope in ("client", "own") else ""
    show = min(max(show, 25), 1000)
    filters = {
        "year": year,
        "month": month,
        "category": category,
        "scope": scope,
        "customer_id": customer_id or None,
        "opportunity_id": deal_id or None,
    }
    month_totals = await expenses.month_totals(**filters)
    report = await expenses.report(year)
    cust_page = await customers.list_customers(params=PageParams(page=1, page_size=MAX_PAGE_SIZE))
    opp_page = await opps.list_opportunities(params=PageParams(page=1, page_size=MAX_PAGE_SIZE))
    return render_page(
        request,
        "expenses.html",
        session=session,
        active_module="crm",
        active_nav="crm_expenses",
        page_title="Expenses",
        report=report,
        rows=await expenses.list_rows(limit=show, **filters),
        month_totals=month_totals,
        total_count=sum(n for n, _ in month_totals.values()),
        total_sum=sum((t for _, t in month_totals.values()), Decimal(0)),
        show=show,
        year=year,
        month=month,
        category=category,
        scope=scope,
        customer_id=customer_id,
        deal_id=deal_id,
        custom_categories=await expenses.custom_categories(),
        budgets=await expenses.budget_status(),
        periods=PERIODS,
        customer_names={c.id: c.name for c in cust_page.items},
        today=today,
        categories=categories,
        recurring_labels=RECURRING,
        months=MONTHS,
        customers=cust_page.items,
        opportunities=opp_page.items,
    )


@router.post("/web/expenses")
async def web_add_expense(
    request: Request,
    session: WebStaffDep,
    expenses: ExpenseServiceDep,
    notifications: NotificationServiceDep,
    amount: Annotated[str, Form()],
    category: Annotated[str, Form()] = "other",
    spent_on: Annotated[str, Form()] = "",
    vendor: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    recurring: Annotated[str, Form()] = "",
    customer_id: Annotated[str, Form()] = "",
    opportunity_id: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    try:
        day = _parse_opt_date(spent_on) or expenses.today()
    except ValueError as exc:
        raise ValidationError("Date is not valid.", code="web.invalid_date") from exc
    exp = await expenses.add(
        spent_on=day,
        amount=_form_number(amount, "0", "Amount"),
        category=category,
        vendor=vendor,
        note=note,
        recurring=recurring,
        customer_id=_opt_int(customer_id),
        opportunity_id=_opt_int(opportunity_id),
        created_by_id=session.principal.user_id,
    )
    await _alert_limits(exp, expenses, notifications, session.principal.user_id)
    return redirect_see_other(next or f"/sales/expenses?year={day.year}", request=request)


@router.post("/web/expenses/{expense_id}/repeat")
async def web_repeat_expense(
    request: Request,
    expense_id: int,
    session: WebStaffDep,
    expenses: ExpenseServiceDep,
    notifications: NotificationServiceDep,
    next: str = "",
) -> Response:
    exp = await expenses.repeat(expense_id, created_by_id=session.principal.user_id)
    await _alert_limits(exp, expenses, notifications, session.principal.user_id)
    return redirect_see_other(next or "/sales/expenses", request=request)


@router.post("/web/expenses/{expense_id}/delete")
async def web_delete_expense(
    request: Request,
    expense_id: int,
    _session: WebStaffDep,
    expenses: ExpenseServiceDep,
    next: str = "",
) -> Response:
    await expenses.delete(expense_id)
    return redirect_see_other(next or "/sales/expenses", request=request)


@router.post("/web/expenses/limits")
async def web_add_limit(
    request: Request,
    _session: WebAdminDep,
    expenses: ExpenseServiceDep,
    amount: Annotated[str, Form()],
    period: Annotated[str, Form()] = "monthly",
    category: Annotated[str, Form()] = "",
    next: str = "",
) -> Response:
    await expenses.add_budget(
        period=period, amount=_form_number(amount, "0", "Limit"), category=category
    )
    return redirect_see_other(next or "/sales/expenses", request=request)


@router.post("/web/expenses/limits/{budget_id}/delete")
async def web_delete_limit(
    request: Request,
    budget_id: int,
    _session: WebAdminDep,
    expenses: ExpenseServiceDep,
    next: str = "",
) -> Response:
    await expenses.delete_budget(budget_id)
    return redirect_see_other(next or "/sales/expenses", request=request)


@router.post("/web/expenses/categories")
async def web_add_category(
    request: Request,
    _session: WebStaffDep,
    expenses: ExpenseServiceDep,
    label: Annotated[str, Form()],
    next: str = "",
) -> Response:
    await expenses.add_category(label)
    return redirect_see_other(next or "/sales/expenses", request=request)


@router.post("/web/expenses/categories/{category_id}/delete")
async def web_delete_category(
    request: Request,
    category_id: int,
    _session: WebAdminDep,
    expenses: ExpenseServiceDep,
    next: str = "",
) -> Response:
    await expenses.delete_category(category_id)
    return redirect_see_other(next or "/sales/expenses", request=request)
