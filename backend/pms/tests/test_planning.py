"""Milestones, time logs, dependencies, health and the Kanban board."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from meta_connector.roles import AGENT, set_role
from pms import services
from pms.models import Milestone, Project, Task

pytestmark = pytest.mark.django_db


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@test.com", "pw")
    set_role(user, AGENT)
    return user


@pytest.fixture
def project(agent):
    return Project.objects.create(name="Site", owner=agent)


def test_status_change_stamps_started_and_completed(project):
    t = Task.objects.create(project=project, title="Build")
    assert t.started_at is None and t.completed_at is None
    t.status = Task.Status.WORKING
    t.save(update_fields=["status"])
    t.refresh_from_db()
    assert t.started_at is not None
    t.status = Task.Status.DONE
    t.save()
    assert t.completed_at is not None
    t.status = Task.Status.OPEN
    t.save()
    assert t.completed_at is None


def test_time_log_adds_and_removes_hours(project, agent):
    t = Task.objects.create(project=project, title="Build", actual_hours=Decimal("1"))
    entry = services.log_time(t, agent, "2.5", note="layout")
    t.refresh_from_db()
    assert t.actual_hours == Decimal("3.50")
    services.delete_time_log(entry)
    t.refresh_from_db()
    assert t.actual_hours == Decimal("1.00")
    with pytest.raises(ValidationError):
        services.log_time(t, agent, "30")


def test_health_on_track_at_risk_delayed(project):
    today = timezone.localdate()
    assert project.health == "on_track"
    Task.objects.create(project=project, title="Late", due_date=today - timedelta(days=1))
    assert project.health == "at_risk"
    Milestone.objects.create(project=project, title="Launch", due_date=today - timedelta(days=1))
    assert project.health == "delayed"
    project.status = Project.Status.COMPLETED
    assert project.health == ""


def test_list_shows_health(client, project, agent):
    Task.objects.create(project=project, title="Late", due_date=timezone.localdate() - timedelta(days=2))
    client.force_login(agent)
    html = client.get(reverse("pms:projects")).content.decode()
    assert "At risk" in html


def test_board_move_returns_open_blockers(client, project, agent):
    first = Task.objects.create(project=project, title="Design")
    second = Task.objects.create(project=project, title="Build")
    second.blocked_by.add(first)
    client.force_login(agent)
    url = reverse("pms:project-board", args=[project.pk])
    assert "Design" in client.get(url).content.decode()
    res = client.post(url, {"action": "move", "task_id": second.pk, "status": "working"}, HTTP_ACCEPT="application/json")
    assert res.json() == {"ok": True, "status": "working", "blocked_by": ["Design"]}
    second.refresh_from_db()
    assert second.status == "working"


def test_milestones_and_time_log_through_pages(client, project, agent, django_user_model):
    client.force_login(agent)
    purl = reverse("pms:project", args=[project.pk])
    client.post(purl, {"action": "milestone_add", "title": "Design approved", "due_date": "2030-01-01"})
    m = project.milestones.get()
    client.post(purl, {"action": "milestone_toggle", "milestone_id": m.pk})
    m.refresh_from_db()
    assert m.done
    assert "Design approved" in client.get(purl).content.decode()

    t = Task.objects.create(project=project, title="Build", milestone=m)
    turl = reverse("pms:task", args=[t.pk])
    client.post(turl, {"action": "log_time", "hours": "1.5", "note": "header"})
    t.refresh_from_db()
    assert t.actual_hours == Decimal("1.50")
    assert "header" in client.get(turl).content.decode()

    other = django_user_model.objects.create_user("other", "o@test.com", "pw")
    set_role(other, AGENT)
    project.members.add(other)
    client.force_login(other)
    assert client.post(turl, {"action": "delete_log", "log_id": t.time_logs.get().pk}).status_code == 403

    client.force_login(agent)  # owner can remove milestones; tasks keep living
    client.post(purl, {"action": "milestone_delete", "milestone_id": m.pk})
    t.refresh_from_db()
    assert t.milestone is None
