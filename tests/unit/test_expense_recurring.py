"""Fixed monthly cost and 'not logged this month' from repeating expenses."""

from datetime import date
from decimal import Decimal

from app.modules.crm.models.crm_models import Expense
from app.modules.crm.services.expense_service import recurring_status


def _e(i: int, d: date, amt: str, rec: str, vendor: str, cat: str = "hosting") -> Expense:
    return Expense(
        id=i, spent_on=d, amount=Decimal(amt), recurring=rec, vendor=vendor, category=cat
    )


def test_recurring_status_dedupes_and_flags_due() -> None:
    today = date(2026, 12, 18)
    rows = [
        _e(1, date(2026, 10, 5), "1000", "monthly", "Hetzner"),  # older bill, replaced by id 2
        _e(2, date(2026, 11, 5), "1200", "monthly", "hetzner "),  # latest: due for December
        _e(3, date(2026, 12, 2), "500", "monthly", "OpenAI", "ai_api"),  # already logged
        _e(4, date(2026, 3, 1), "1200", "yearly", "GoDaddy", "domain"),  # 100 a month
        _e(5, date(2026, 9, 1), "999", "monthly", "OldTool", "software"),  # >62 days: cancelled
    ]
    burn, due = recurring_status(rows, today)
    assert burn == Decimal("1800.00")
    assert [e.id for e in due] == [2]


def test_crossed_level() -> None:
    from app.modules.crm.services.expense_service import crossed_level

    d = Decimal
    assert crossed_level(d(700), d(900), d(1000)) == "near"
    assert crossed_level(d(900), d(1000), d(1000)) == "over"
    assert crossed_level(d(100), d(1500), d(1000)) == "over"  # jump past both: one alert
    assert crossed_level(d(1100), d(1300), d(1000)) == ""  # already over: no repeat alert
    assert crossed_level(d(100), d(200), d(1000)) == ""


def test_money_format_and_open_pipeline() -> None:
    from app.web.deps import _fmt_currency
    from app.web.routes_auth import enrich_crm_summary

    assert _fmt_currency(-20000) == "-₹20,000"
    assert _fmt_currency(1499.5) == "₹1,499.50"
    summary = enrich_crm_summary(
        {
            "pipeline_by_stage": {
                "won": {"count": 1, "estimated_value": "12"},
                "proposal": {"count": 2, "estimated_value": "500"},
                "lost": {"count": 1, "estimated_value": "99"},
            }
        }
    )
    assert summary["pipeline_value"] == Decimal("500") and summary["open_opportunities"] == 2
    assert summary["won_revenue"] == Decimal("12")
