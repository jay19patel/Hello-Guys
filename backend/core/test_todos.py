"""To-Do / My Day: quick-add parsing, reminders, repeats, edit and delete."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from core import follow_ups as followups
from core.models import FollowUp
from core.roles import AGENT, set_role

pytestmark = pytest.mark.django_db
TZ = timezone.get_current_timezone()
NOW = datetime(2026, 12, 2, 11, 0, tzinfo=TZ)  # a Wednesday


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@example.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


@pytest.mark.parametrize("text, due, kind, title", [
    ("call Rahul tomorrow 3pm about website", (12, 3, 15, 0), "call", "Call Rahul about website"),
    ("kal 3 baje invoice bhejna", (12, 3, 15, 0), "payment", "Invoice bhejna"),
    ("send deck friday at 10:30", (12, 4, 10, 30), "todo", "Send deck"),
    ("review PR 9am", (12, 3, 9, 0), "todo", "Review PR"),  # 9am already passed today -> tomorrow
    ("buy 2 chairs", (12, 2, 12, 0), "todo", "Buy 2 chairs"),  # no time -> next full hour
])
def test_quick_add_local_parser(text, due, kind, title):
    out = followups.parse_quick_todo_locally(text, now=NOW)
    assert (out["due_at"].month, out["due_at"].day, out["due_at"].hour, out["due_at"].minute) == due
    assert out["kind"] == kind
    assert out["title"] == title


def test_quick_add_falls_back_without_llm():
    with patch("hello_guy_ai.models.LLMModel.default", return_value=None):
        assert followups.parse_quick_todo("call Riya tomorrow 4pm", now=NOW)["kind"] == "call"


def test_reminder_fires_before_due_with_lead_time(agent):
    soon = timezone.now() + timedelta(minutes=20)
    followups.schedule_follow_up(title="Call", due_at=soon, assigned_to=agent, notify_now=False, remind_before_minutes=30)
    followups.schedule_follow_up(title="Later", due_at=soon, assigned_to=agent, notify_now=False)
    assert followups.notify_due_follow_ups() == 1
    assert agent.global_notifications.filter(title__startswith="Coming up at").exists()


@pytest.mark.parametrize("recurrence, start, expected", [
    ("daily", datetime(2026, 12, 1, 9, tzinfo=TZ), datetime(2026, 12, 4, 9, tzinfo=TZ)),  # Dec 3 9:00 already passed
    ("weekdays", datetime(2026, 11, 27, 9, tzinfo=TZ), datetime(2026, 12, 4, 9, tzinfo=TZ)),  # from a Friday, skips the weekend
    ("weekly", datetime(2026, 11, 30, 9, tzinfo=TZ), datetime(2026, 12, 7, 9, tzinfo=TZ)),
    ("monthly", datetime(2026, 10, 31, 9, tzinfo=TZ), datetime(2026, 12, 31, 9, tzinfo=TZ)),
])
def test_next_occurrence(recurrence, start, expected):
    nxt = followups.next_occurrence(start, recurrence, now=NOW + timedelta(days=1))
    assert timezone.localtime(nxt).replace(tzinfo=None) == expected.replace(tzinfo=None)


def test_weekdays_friday_rolls_to_monday():
    fri = datetime(2026, 12, 4, 9, tzinfo=TZ)
    assert timezone.localtime(followups.next_occurrence(fri, "weekdays", now=fri)).day == 7


def test_completing_a_repeating_item_creates_the_next_one(agent):
    fu = followups.schedule_follow_up(title="Standup", due_at=timezone.now() - timedelta(hours=1), assigned_to=agent,
                                      notify_now=False, recurrence="daily", remind_before_minutes=10)
    followups.complete_follow_up(fu)
    nxt = FollowUp.objects.get(status="pending", title="Standup")
    assert nxt.due_at > timezone.now() and nxt.recurrence == "daily" and nxt.remind_before_minutes == 10


def test_my_day_quick_add_edit_and_delete(client, agent):
    client.force_login(agent)
    assert client.get(reverse("core:today")).status_code == 200
    with patch("hello_guy_ai.models.LLMModel.default", return_value=None):
        client.post(reverse("core:quick-todo"), {"text": "call Rahul tomorrow 3pm"})
    fu = FollowUp.objects.get(assigned_to=agent)
    assert fu.kind == "call" and fu.title == "Call Rahul"
    assert "Call Rahul" in client.get(reverse("core:today")).content.decode()

    url = reverse("core:follow-up-action", args=[fu.pk])
    client.post(url, {"action": "update", "title": "Call Rahul re: quote", "due_at": "2030-01-05T15:00",
                      "kind": "call", "remind_before_minutes": "30", "recurrence": "weekly", "note": "ask budget"})
    fu.refresh_from_db()
    assert (fu.title, fu.recurrence, fu.remind_before_minutes, fu.note) == ("Call Rahul re: quote", "weekly", 30, "ask budget")
    assert timezone.localtime(fu.due_at).hour == 15

    client.post(url, {"action": "delete"})
    assert not FollowUp.objects.filter(pk=fu.pk).exists()


def test_cannot_edit_someone_elses_item(client, agent, django_user_model):
    other = django_user_model.objects.create_user("other", "o@example.com", "pw", is_staff=True)
    set_role(other, AGENT)
    fu = followups.schedule_follow_up(title="Private", due_at=timezone.now(), assigned_to=other, notify_now=False)
    client.force_login(agent)
    assert client.post(reverse("core:follow-up-action", args=[fu.pk]), {"action": "delete"}).status_code == 404
