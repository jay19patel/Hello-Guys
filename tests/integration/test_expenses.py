"""Expenses: own and client costs, money report, client profit, repeat and delete."""

import re
from datetime import date

import httpx
from app.modules.crm.models import Expense, ExpenseBudget, ExpenseCategory
from app.modules.workspace_ops.models.notification import GlobalNotification
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.helpers import web_login


async def _login(client: httpx.AsyncClient) -> None:
    await web_login(client, "founder")


async def test_expenses_report_and_client_profit(client: httpx.AsyncClient) -> None:
    await _login(client)
    today = date.today()
    await client.post(
        "/web/crm/opportunities",
        data={"customer_name": "Ravi Foods", "title": "Ravi website", "estimated_value": "60000"},
        follow_redirects=False,
    )
    opps = (await client.get("/api/v1/crm/opportunities")).json()
    opp = next(
        o
        for o in (opps["items"] if isinstance(opps, dict) else opps)
        if o["title"] == "Ravi website"
    )
    oid, cid = opp["id"], opp["customer_id"]

    # Client paid 20,000.
    await client.post("/web/crm/payments", data={"opportunity_id": str(oid), "amount": "20000"})
    page = await client.get("/sales/payments")
    ms_id = page.text.split("/sales/invoices/")[1].split('"')[0]
    await client.post(f"/web/crm/payments/{ms_id}/paid", follow_redirects=False)

    # Own cost (AI API) and a client cost (their server) via the deal page form.
    own = await client.post(
        "/web/expenses",
        data={"amount": "1,500", "category": "ai_api", "vendor": "OpenAI", "recurring": "monthly"},
        follow_redirects=False,
    )
    assert own.status_code == 303
    client_cost = await client.post(
        f"/web/expenses?next=/sales/deals/{oid}",
        data={
            "amount": "2500",
            "category": "hosting",
            "vendor": "Hetzner",
            "opportunity_id": str(oid),
        },
        follow_redirects=False,
    )
    assert client_cost.headers["location"] == f"/sales/deals/{oid}"

    bad = await client.post("/web/expenses", data={"amount": "-5", "category": "ai_api"})
    assert bad.status_code in (400, 422)
    bad_cat = await client.post("/web/expenses", data={"amount": "5", "category": "nope"})
    assert bad_cat.status_code in (400, 422)

    html = (await client.get(f"/sales/expenses?year={today.year}")).text
    for expected in (
        "₹20,000",
        "₹4,000",
        "Profit ₹16,000",
        "OpenAI",
        "Hetzner",
        "Ravi Foods",
        "₹17,500",
    ):
        assert expected in html, expected
    assert "expensesMonthlyChart" in html and "expensesCategoryChart" in html

    own_only = (await client.get(f"/sales/expenses?year={today.year}&scope=own")).text
    assert "OpenAI" in own_only and "1 expense · " in own_only  # client server cost filtered out

    # Costs show customer-wise: on the customer page, not on the deal page.
    cust = (await client.get(f"/sales/customers/{cid}")).text
    assert "Spent on this customer" in cust and "Hetzner" in cust and "₹17,500" in cust
    assert "Spent on this" not in (await client.get(f"/sales/deals/{oid}")).text

    # Filter by customer and by deal; "Spent per Deal" lists the deal.
    by_cust = (await client.get(f"/sales/expenses?year={today.year}&customer_id={cid}")).text
    assert "1 expense · " in by_cust and "Spent per Deal" in by_cust
    by_deal = (await client.get(f"/sales/expenses?year={today.year}&deal_id={oid}")).text
    assert "1 expense · " in by_deal
    assert "My business" in html and "For clients" in html  # global view tabs

    # Repeat logs a copy today; delete removes it.
    exp_id = re.search(r"/web/expenses/(\d+)/repeat", html).group(1)  # type: ignore[union-attr]
    rep = await client.post(f"/web/expenses/{exp_id}/repeat", follow_redirects=False)
    assert rep.status_code == 303
    html2 = (await client.get(f"/sales/expenses?year={today.year}")).text
    assert "3 expenses · " in html2
    gone = await client.post(f"/web/expenses/{exp_id}/delete", follow_redirects=False)
    assert gone.status_code == 303
    assert (await client.post("/web/expenses/99999/delete")).status_code == 404


async def test_custom_category_limits_and_alerts(
    client: httpx.AsyncClient, sqlite_engine: AsyncEngine
) -> None:
    await _login(client)
    year = date.today().year
    made = await client.post(
        "/web/expenses/categories", data={"label": " Lunch "}, follow_redirects=False
    )
    assert made.status_code == 303
    dup = await client.post("/web/expenses/categories", data={"label": "lunch"})
    assert dup.status_code in (400, 422)  # same name twice is refused
    async with AsyncSession(sqlite_engine) as s:
        cat = (await s.execute(select(ExpenseCategory))).scalar_one()
    assert (cat.key, cat.label) == ("c_lunch", "Lunch")

    lim = await client.post(
        "/web/expenses/limits",
        data={"period": "daily", "amount": "500", "category": "c_lunch"},
        follow_redirects=False,
    )
    assert lim.status_code == 303
    await client.post("/web/expenses", data={"amount": "300", "category": "c_lunch"})
    await client.post("/web/expenses", data={"amount": "100", "category": "c_lunch"})
    await client.post("/web/expenses", data={"amount": "999", "category": "ai_api"})

    async with AsyncSession(sqlite_engine) as s:
        titles = list((await s.execute(select(GlobalNotification.title))).scalars())
    assert titles == ["Spending reached 80% of your daily lunch limit"]

    await client.post("/web/expenses", data={"amount": "200", "category": "c_lunch"})
    async with AsyncSession(sqlite_engine) as s:
        titles = list((await s.execute(select(GlobalNotification.title))).scalars())
    assert "Spending crossed your daily lunch limit" in titles

    html = (await client.get(f"/sales/expenses?year={year}")).text
    assert "Spending Limits" in html and "120%" in html and "Daily Lunch" in html
    by_cat = (await client.get(f"/sales/expenses?year={year}&category=c_lunch")).text
    assert "3 expenses · " in by_cat and "₹600" in by_cat

    # Deleting the category moves its expenses to Other and removes its limit.
    gone = await client.post(f"/web/expenses/categories/{cat.id}/delete", follow_redirects=False)
    assert gone.status_code == 303
    async with AsyncSession(sqlite_engine) as s:
        cats = list((await s.execute(select(Expense.category))).scalars())
        budgets = list((await s.execute(select(ExpenseBudget))).scalars())
    assert sorted(cats) == ["ai_api", "other", "other", "other"] and budgets == []


async def test_expense_list_pages_by_25_with_full_totals(client: httpx.AsyncClient) -> None:
    await _login(client)
    year = date.today().year
    for i in range(30):
        await client.post(
            "/web/expenses",
            data={
                "amount": "10",
                "category": "other",
                "vendor": f"Row {i}",
                "spent_on": f"{year}-01-15",
            },
        )
    html = (await client.get(f"/sales/expenses?year={year}")).text
    assert "30 expenses · " in html and "₹300" in html  # totals cover all rows, not just shown ones
    assert html.count("/repeat?next=") == 25 and "Show more · 5 left" in html
    assert f"Jan {year}" in html  # month group header
    more = (await client.get(f"/sales/expenses?year={year}&show=50")).text
    assert more.count("/repeat?next=") == 30 and "Show more" not in more
