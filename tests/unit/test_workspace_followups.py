"""Unit tests for follow-up parsing, recurrence and URL guards (Django core parity)."""

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.modules.workspace_ops.services.followup_service import (
    QuickTodoParser,
    as_utc,
    next_occurrence,
)
from app.modules.workspace_ops.services.notification_service import safe_url

IST = ZoneInfo("Asia/Kolkata")
# Wednesday 2026-12-09 12:00 IST
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=IST).astimezone(UTC)


def _parse(text: str) -> Any:
    return QuickTodoParser(IST).parse(text, now=NOW)


def test_quick_todo_reads_times_in_workspace_timezone() -> None:
    p = _parse("call Rahul tomorrow 3pm")
    assert p.due_at == datetime(2026, 12, 10, 15, 0, tzinfo=IST)
    assert p.kind == "call"
    assert p.title == "Call Rahul"


def test_quick_todo_hinglish_baje_and_parts_of_day() -> None:
    assert _parse("kal 3 baje invoice bhejna").due_at == datetime(2026, 12, 10, 15, 0, tzinfo=IST)
    p = _parse("kal shaam urgent call client")
    assert p.due_at == datetime(2026, 12, 10, 18, 0, tzinfo=IST)
    assert p.priority == "urgent"


def test_quick_todo_defaults_and_bare_numbers() -> None:
    p = _parse("send 2 invoices")
    assert p.due_at == datetime(2026, 12, 9, 13, 0, tzinfo=IST)  # next full hour
    assert p.title == "Send 2 invoices"
    assert _parse("review deck friday").due_at == datetime(2026, 12, 11, 10, 0, tzinfo=IST)
    # A past time today with no day word rolls to tomorrow.
    assert _parse("standup at 9").due_at == datetime(2026, 12, 10, 9, 0, tzinfo=IST)


def test_next_occurrence_skips_missed_periods_and_keeps_month_anchor() -> None:
    due = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    assert next_occurrence(due, "daily", now=NOW, tz=IST) == datetime(
        2026, 12, 10, 10, 0, tzinfo=IST
    )
    assert next_occurrence(due, "weekly", now=NOW, tz=IST) == datetime(
        2026, 12, 15, 10, 0, tzinfo=IST
    )
    jan31 = datetime(2026, 1, 31, 9, 0, tzinfo=IST)
    feb = next_occurrence(jan31, "monthly", now=jan31, tz=IST)
    assert feb == datetime(2026, 2, 28, 9, 0, tzinfo=IST)
    # Like Django, the anchor is the stored due day, so the chain continues from the 28th.
    assert next_occurrence(feb, "monthly", now=feb, tz=IST) == datetime(
        2026, 3, 28, 9, 0, tzinfo=IST
    )
    fri = datetime(2026, 12, 11, 10, 0, tzinfo=IST)
    assert next_occurrence(fri, "weekdays", now=fri, tz=IST) == datetime(
        2026, 12, 14, 10, 0, tzinfo=IST
    )
    assert next_occurrence(due, "bogus", now=NOW, tz=IST) is None


def test_as_utc_and_safe_url() -> None:
    assert as_utc(datetime(2026, 1, 1, 10, 0), IST) == datetime(2026, 1, 1, 4, 30, tzinfo=UTC)
    assert as_utc(datetime(2026, 1, 1, 10, 0)) == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    assert safe_url("/crm/1") == "/crm/1"
    assert safe_url("https://x.io/a") == "https://x.io/a"
    for bad in ("javascript:alert(1)", "//evil.com", "/a b", "data:text/html,x"):
        assert safe_url(bad) == ""
